"""Поиск по коду конфигурации: индекс процедур и функций выгрузок и code_search."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from .bsl_modules import KINDS, ModuleInfo, describe_module, iter_modules, parse_methods
from .calls import EXPRESSION, MethodLocator, find_calls, line_text
from .config import Settings
from .help import make_embedder
from .projects import Project, ProjectError, load_projects, resolve_project, to_host_path
from .search import Document, Embedder, SearchError, SearchIndex, make_client, normalize

log = logging.getLogger(__name__)

_CHUNK = 1000
_UUID_NAMESPACE = uuid.UUID("0b5c3f6e-8f43-4a8f-9d55-3c0de5ea2c11")
_KEYWORD_FIELDS = ("project", "module_keys")
_CALL_FIELDS = ("project", "callee")
# Сколько мест вызова одного имени читаем из индекса за раз
_CALLS_SCAN = 5000
_CALLS_NOTE = (
    "Не видны вызовы по строке (ВыполнитьМетодКонфигурации, Вычислить) и подписки на события."
)
# Менеджеры объектов в коде: Справочники.X, Документы.X… Английское имя менеджера совпадает
# с именем папки выгрузки (Catalogs, Documents…)
_MANAGERS_RU = {
    "AccountingRegisters": "РегистрыБухгалтерии",
    "AccumulationRegisters": "РегистрыНакопления",
    "BusinessProcesses": "БизнесПроцессы",
    "CalculationRegisters": "РегистрыРасчета",
    "Catalogs": "Справочники",
    "ChartsOfAccounts": "ПланыСчетов",
    "ChartsOfCalculationTypes": "ПланыВидовРасчета",
    "ChartsOfCharacteristicTypes": "ПланыВидовХарактеристик",
    "Constants": "Константы",
    "DataProcessors": "Обработки",
    "DocumentJournals": "ЖурналыДокументов",
    "Documents": "Документы",
    "Enums": "Перечисления",
    "ExchangePlans": "ПланыОбмена",
    "InformationRegisters": "РегистрыСведений",
    "Reports": "Отчеты",
    "Tasks": "Задачи",
}


def _kind_folder(word: str) -> str | None:
    """Папка выгрузки по виду объекта: Справочник, Catalog, Справочники, Catalogs."""
    key = normalize(word)
    for folder, (kind_ru, kind_en) in KINDS.items():
        names = {kind_ru, kind_en, folder, _MANAGERS_RU.get(folder, "")}
        if key in {normalize(name) for name in names if name}:
            return folder
    return None


def _manager_owners(folder: str, name: str) -> set[str]:
    """Как в коде пишут менеджер объекта: «справочники.товары», «catalogs.товары»."""
    owners = {normalize(f"{folder}.{name}")}
    if folder in _MANAGERS_RU:
        owners.add(normalize(f"{_MANAGERS_RU[folder]}.{name}"))
    return owners


def _common_modules(projects: list[Project]) -> set[str]:
    """Имена общих модулей проектов (в нижнем регистре): Имя.Метод( у них — не переменная."""
    names: set[str] = set()
    for project in projects:
        for root in [project.path, *project.extensions]:
            folder = Path(root) / "CommonModules"
            if folder.is_dir():
                names |= {normalize(xml.stem) for xml in folder.glob("*.xml")}
    return names


def _call_order(hit: dict[str, Any]) -> tuple[str, str, int]:
    return (hit.get("project", ""), hit.get("path", ""), hit.get("line", 0))


def _split_by_module(
    hits: list[dict[str, Any]], module: str, common: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Вызовы модуля module и вызовы через переменную или выражение (модуль не известен).

    module — «Справочник.Товары», «Справочники.Товары», «ОбщегоНазначения» или «Товары».
    С видом объекта сравнивается вся цепочка перед методом, поэтому Справочники.X и
    Документы.X не путаются. Вызовы других модулей и менеджеров отбрасываются.
    """
    parts = [part for part in module.split(".") if part]
    folder = _kind_folder(parts[0]) if len(parts) >= 2 else None
    name = normalize(parts[1] if folder else parts[-1])
    # Ключ модуля в индексе — по единственному числу: «справочник.товары»
    own = normalize(f"{KINDS[folder][0]}.{parts[1]}" if folder else module)
    # У общего модуля менеджера нет: вызов пишут как Модуль.Метод(
    owners = _manager_owners(folder, name) if folder in _MANAGERS_RU else {name}
    matched: list[dict[str, Any]] = []
    indirect: list[dict[str, Any]] = []
    for hit in hits:
        qualifier = hit.get("qualifier", "")
        # В старом индексе нет owner: сравниваем последнее имя, как раньше
        owner = hit.get("owner", qualifier)
        if qualifier == "":
            if own in hit.get("module_keys", []):
                matched.append(hit)
        elif owner in owners or ("owner" not in hit and qualifier == name):
            matched.append(hit)
        elif owner == EXPRESSION or ("." not in owner and owner not in common):
            indirect.append(hit)
    return matched, indirect


class CodeError(Exception):
    """Ошибка поиска по коду, текст которой можно показать модели."""


@dataclass(frozen=True)
class CodeReport:
    project: str
    modules: int
    methods: int
    calls: int = 0

    def text(self) -> str:
        return (
            f"Проект {self.project}: модулей {self.modules}, процедур и функций {self.methods}, "
            f"мест вызова {self.calls}."
        )


def _modules(project: Project) -> Iterator[tuple[Path, str, ModuleInfo, str]]:
    """(путь, подпись модуля, сведения о модуле, текст) — основная выгрузка и расширения."""
    roots = [(Path(project.path), "")] + [
        (Path(extension), Path(extension).name) for extension in project.extensions
    ]
    for root, extension in roots:
        if not root.is_dir():
            log.warning("нет папки выгрузки %s", root)
            continue
        for path in iter_modules(root):
            info = describe_module(root, path)
            try:
                text = path.read_text("utf-8-sig", errors="replace")
            except OSError as error:
                log.warning("не прочитан %s: %s", path, error)
                continue
            title = f"[{extension}] {info.title}" if extension else info.title
            yield path, title, info, text


def _documents(project: Project, names: set[str] | None = None) -> Iterator[list[Document]]:
    """Процедуры проекта пачками; names собирает их имена (в нижнем регистре)."""
    chunk: list[Document] = []
    for path, title, info, text in _modules(project):
        for method in parse_methods(text):
            if names is not None:
                names.add(method.name.lower())
            payload: dict[str, Any] = {
                "project": project.name,
                "path": path.as_posix(),
                "line": method.line,
                "end_line": method.end_line,
                "name": method.name,
                "signature": method.signature,
                "comment": method.comment[:500],
                "module": title,
                "module_keys": sorted({normalize(k) for k in info.keys}),
                "export": method.export,
                "api": method.api,
                "region": method.region,
                "annotation": method.annotation,
            }
            bm25 = (
                f"{method.name} {method.name} {info.title} {method.comment} "
                f"{method.region} {method.body}"
            )
            embed = f"{info.title}.{method.name}. {method.comment[:500]}".strip()
            key = f"{project.name}:{path.as_posix()}:{method.line}"
            point_id = str(uuid.uuid5(_UUID_NAMESPACE, key))
            chunk.append(Document(id=point_id, text=bm25, embed_text=embed, payload=payload))
            if len(chunk) >= _CHUNK:
                yield chunk
                chunk = []
    if chunk:
        yield chunk


def _call_documents(project: Project, names: set[str]) -> Iterator[list[Document]]:
    """Места вызова процедур проекта пачками: только имена, объявленные в проекте."""
    chunk: list[Document] = []
    for path, title, info, text in _modules(project):
        calls = find_calls(text, names)
        if not calls:
            continue
        locator = MethodLocator(parse_methods(text, body_limit=0))
        lines = text.split("\n")
        keys = sorted({normalize(k) for k in info.keys})
        for call in calls:
            payload: dict[str, Any] = {
                "project": project.name,
                "callee": call.name.lower(),
                "name": call.name,
                "qualifier": call.qualifier,
                "owner": normalize(call.owner),
                "module": title,
                "module_keys": keys,
                "method": locator.at(call.line),
                "path": path.as_posix(),
                "line": call.line,
                "text": line_text(lines, call.line),
            }
            key = f"{project.name}:{path.as_posix()}:{call.line}:{call.column}"
            point_id = str(uuid.uuid5(_UUID_NAMESPACE, key))
            chunk.append(Document(id=point_id, text=call.name, embed_text="", payload=payload))
            if len(chunk) >= _CHUNK:
                yield chunk
                chunk = []
    if chunk:
        yield chunk


class CodeService:
    def __init__(
        self,
        settings: Settings,
        *,
        client: AsyncQdrantClient | None = None,
        embedder: Embedder | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._embedder = embedder if embedder is not None else make_embedder(settings)
        self._index: SearchIndex | None = None
        self._calls: SearchIndex | None = None

    @property
    def index(self) -> SearchIndex:
        if self._index is None:
            client = self._client or make_client(self.settings.qdrant_url)
            self._index = SearchIndex(client, self.settings.code_collection, self._embedder)
        return self._index

    @property
    def calls(self) -> SearchIndex:
        """Индекс мест вызова: точный поиск по имени, без эмбеддингов."""
        if self._calls is None:
            client = self._client or self.index.client
            self._calls = SearchIndex(client, self.settings.calls_collection, None)
        return self._calls

    def _projects(self) -> dict[str, Project]:
        try:
            projects = load_projects(self.settings.projects_file, self.settings.projects_root)
        except ProjectError as error:
            raise CodeError(str(error)) from error
        if not projects:
            raise CodeError("проекты не настроены: заполните projects.yaml")
        return projects

    async def reindex(self, project_name: str | None = None) -> list[CodeReport]:
        """Один проект — заменить его часть индекса; без имени — пересобрать всё."""
        projects = self._projects()
        if project_name:
            if project_name not in projects:
                known = ", ".join(projects)
                raise CodeError(f"проект «{project_name}» не найден. Проекты: {known}")
            selected = [projects[project_name]]
        else:
            selected = list(projects.values())
            await self._call(self.index.drop())
            await self._call(self.calls.drop())
        reports = []
        for project in selected:
            modules: set[str] = set()
            names: set[str] = set()

            def chunks(
                project: Project = project, modules: set[str] = modules, names: set[str] = names
            ):
                for chunk in _documents(project, names):
                    modules.update(d.payload["path"] for d in chunk)
                    yield chunk

            count = await self._call(
                self.index.add_part(("project", project.name), chunks(), _KEYWORD_FIELDS)
            )
            calls = await self._call(
                self.calls.add_part(
                    ("project", project.name), _call_documents(project, names), _CALL_FIELDS
                )
            )
            reports.append(CodeReport(project.name, len(modules), count, calls))
            log.info("%s: %d процедур, %d мест вызова", project.name, count, calls)
        return reports

    async def callers(
        self, method: str, module: str | None = None, project: str | None = None
    ) -> str:
        """Где вызывается процедура или функция конфигурации."""
        method, module = method.strip(), (module or "").strip()
        if not method:
            raise CodeError("укажите имя процедуры или функции")
        if "." in method and not module:
            module, method = method.rsplit(".", 1)
        projects = self._projects()
        try:
            selected = resolve_project(projects, project)
        except ProjectError as error:
            raise CodeError(str(error)) from error
        also = {"project": selected.name} if selected is not None else None
        hits = await self._call(
            self.calls.find("callee", method.lower(), limit=_CALLS_SCAN, also=also)
        )
        truncated = len(hits) >= _CALLS_SCAN
        indirect: list[dict[str, Any]] = []
        if module:
            in_scope = [selected] if selected is not None else list(projects.values())
            hits, indirect = _split_by_module(hits, module, _common_modules(in_scope))
        hits.sort(key=_call_order)
        indirect.sort(key=_call_order)
        target = f"{module}.{method}" if module else method
        scope = f"в проекте {selected.name}" if selected else "во всех проектах"
        if not hits and not indirect:
            return f"Вызовов {target} {scope} не найдено. {_CALLS_NOTE}"
        limit = self.settings.max_results * 4
        if hits:
            shown = min(limit, len(hits))
            lines = [f"Вызовы {target} {scope}: найдено {len(hits)}, показано {shown}."]
            lines += self._call_lines(hits[:limit], selected)
            if len(hits) > limit:
                lines.append("Остальные не показаны: уточните module или project.")
        else:
            lines = [f"Прямых вызовов {target} {scope} нет."]
        if indirect:
            shown = min(limit, len(indirect))
            lines += [
                "",
                f"Ещё {len(indirect)} вызовов {method} через переменную или выражение, модуль "
                f"не определён (например Менеджер.{method}()); показано {shown}:",
                *self._call_lines(indirect[:limit], selected),
            ]
        if not module and len({h.get("owner", h.get("qualifier")) for h in hits}) > 1:
            lines.append(
                "Имя вызывается у разных объектов: укажите module, чтобы оставить вызовы "
                "одного модуля."
            )
        if truncated:
            lines.append(
                f"Из индекса прочитано {_CALLS_SCAN} мест — это предел, часть вызовов могла "
                "не попасть: укажите project."
            )
        lines.append(_CALLS_NOTE)
        return "\n".join(lines)

    def _call_lines(self, hits: list[dict[str, Any]], selected: Project | None) -> list[str]:
        lines = []
        for number, hit in enumerate(hits, 1):
            where_text = to_host_path(
                hit.get("path", ""),
                root=self.settings.projects_root,
                host_root=self.settings.host_projects_root,
            )
            prefix = f"{hit.get('project')}: " if selected is None else ""
            caller = hit.get("method") or "тело модуля"
            module_title = hit.get("module", "")
            lines.append(f"{number}. {prefix}{module_title} → {caller}: {hit.get('text', '')}")
            lines.append(f"   {where_text}:{hit.get('line')}")
        return lines

    async def search(
        self, query: str, project: str | None = None, module: str | None = None
    ) -> str:
        query = query.strip()
        if not query:
            raise CodeError("пустой запрос")
        projects = self._projects()
        try:
            selected = resolve_project(projects, project)
        except ProjectError as error:
            raise CodeError(str(error)) from error
        conditions = []
        if selected is not None:
            conditions.append(_match("project", selected.name))
        if module and module.strip():
            conditions.append(_match("module_keys", normalize(module)))
        where = models.Filter(must=conditions) if conditions else None
        limit = self.settings.max_results
        hits = await self._call(self.index.search(query, limit=limit, where=where))
        scope = f"в проекте {selected.name}" if selected else "во всех проектах"
        if module:
            scope += f", модуль «{module}»"
        if not hits:
            return f"По запросу «{query}» {scope} ничего не найдено."
        lines = [f"Код {scope}, найдено {len(hits)}:"]
        for number, hit in enumerate(hits, 1):
            where_text = to_host_path(
                hit.get("path", ""),
                root=self.settings.projects_root,
                host_root=self.settings.host_projects_root,
            )
            marks = []
            if hit.get("api"):
                marks.append("программный интерфейс")
            if hit.get("annotation"):
                marks.append(f"&{hit['annotation']}")
            mark_text = f" [{', '.join(marks)}]" if marks else ""
            prefix = f"{hit.get('project')}: " if selected is None else ""
            lines.append(
                f"{number}. {prefix}{hit.get('module', '')}.{hit.get('name', '')}{mark_text}"
            )
            lines.append(f"   {hit.get('signature', '')}")
            if hit.get("comment"):
                lines.append(f"   {_first_line(hit['comment'])}")
            lines.append(f"   {where_text}:{hit.get('line')}-{hit.get('end_line')}")
        lines.append("Текст процедуры читайте из файла по указанным строкам.")
        return "\n".join(lines)

    async def counts(self) -> dict[str, int]:
        """Сколько процедур проиндексировано по каждому проекту."""
        result = {}
        for name in self._projects():
            result[name] = await self._call(self.index.count("project", name))
        return result

    async def _call(self, coroutine):
        try:
            return await coroutine
        except SearchError as error:
            message = str(error)
            if "не создан" in message:
                message = (
                    "код не проиндексирован. Выполните: "
                    "docker compose exec onec-mcp onec-mcp reindex code"
                )
            raise CodeError(message) from error


def _match(field: str, value: str) -> models.FieldCondition:
    return models.FieldCondition(key=field, match=models.MatchValue(value=value))


def _first_line(text: str, limit: int = 200) -> str:
    line = text.strip().split("\n", 1)[0]
    return line if len(line) <= limit else line[: limit - 1] + "…"
