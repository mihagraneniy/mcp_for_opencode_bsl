"""Поиск по коду конфигурации: индекс процедур и функций выгрузок и code_search."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from .bsl_modules import describe_module, iter_modules, parse_methods
from .config import Settings
from .help import make_embedder
from .projects import Project, ProjectError, load_projects, resolve_project, to_host_path
from .search import Document, Embedder, SearchError, SearchIndex, make_client, normalize

log = logging.getLogger(__name__)

_CHUNK = 1000
_UUID_NAMESPACE = uuid.UUID("0b5c3f6e-8f43-4a8f-9d55-3c0de5ea2c11")
_KEYWORD_FIELDS = ("project", "module_keys")


class CodeError(Exception):
    """Ошибка поиска по коду, текст которой можно показать модели."""


@dataclass(frozen=True)
class CodeReport:
    project: str
    modules: int
    methods: int

    def text(self) -> str:
        return f"Проект {self.project}: модулей {self.modules}, процедур и функций {self.methods}."


def _documents(project: Project) -> Iterator[list[Document]]:
    """Документы проекта пачками: основная выгрузка и расширения."""
    roots = [(Path(project.path), "")] + [
        (Path(extension), Path(extension).name) for extension in project.extensions
    ]
    chunk: list[Document] = []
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
            for method in parse_methods(text):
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

    @property
    def index(self) -> SearchIndex:
        if self._index is None:
            client = self._client or make_client(self.settings.qdrant_url)
            self._index = SearchIndex(client, self.settings.code_collection, self._embedder)
        return self._index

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
        reports = []
        for project in selected:
            modules: set[str] = set()

            def chunks(project: Project = project, modules: set[str] = modules):
                for chunk in _documents(project):
                    modules.update(d.payload["path"] for d in chunk)
                    yield chunk

            count = await self._call(
                self.index.add_part(("project", project.name), chunks(), _KEYWORD_FIELDS)
            )
            reports.append(CodeReport(project.name, len(modules), count))
            log.info("%s: %d процедур", project.name, count)
        return reports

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
