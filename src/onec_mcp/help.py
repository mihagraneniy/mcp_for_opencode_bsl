"""Справка платформы: сборка индекса из *.hbk и ответы help_search / help_get."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from .config import Settings
from .hbk import HbkError, HelpBook, TreeNode, load_book
from .help_pages import first_sentence, parse_page
from .platform_check import gather_limited
from .search import Document, Embedder, SearchError, SearchIndex, make_client, normalize

log = logging.getLogger(__name__)

# Папка в пути страницы → вид записи
_KIND_BY_FOLDER = {
    "methods": "method",
    "properties": "property",
    "events": "event",
    "ctors": "ctor",
    "fields": "field",
    "params": "param",
    "formparams": "param",
}
KIND_NAMES = {
    "type": "тип",
    "method": "метод",
    "property": "свойство",
    "event": "событие",
    "ctor": "конструктор",
    "field": "поле",
    "param": "параметр",
    "language": "язык",
    "query": "язык запросов",
    "category": "раздел",
    "page": "страница",
}
# Порядок, в котором показываем совпадения по одному имени
_KIND_ORDER = {kind: number for number, kind in enumerate(KIND_NAMES)}
_CATEGORY = re.compile(r"/catalog\d+\.html$")
_GLOBAL_CONTEXT = "/objects/Global context.html"
_VERSION = re.compile(r"\d+\.\d+\.\d+\.\d+")
_UUID_NAMESPACE = uuid.UUID("6f1d3c0e-3f7a-4c55-9a51-0e1c0de0f00d")
_NOT_INDEXED = (
    "справка не проиндексирована. Выполните: "
    "docker compose exec onec-mcp onec-mcp reindex help"
)


class HelpError(Exception):
    """Ошибка справки, текст которой можно показать модели."""


@dataclass
class HelpEntry:
    book: str
    path: str
    kind: str
    name_ru: str
    name_en: str
    owner_ru: str = ""
    owner_en: str = ""
    summary: str = ""
    availability: str = ""
    syntax: str = ""
    text: str = ""
    keys: list[str] = field(default_factory=list)
    # Собственные имена записи без владельца: по ним видно, что метод есть у какого-то типа
    names: list[str] = field(default_factory=list)
    # Метод или свойство глобального контекста: вызывается без имени типа
    global_member: bool = False


def entry_label(payload: dict[str, Any]) -> str:
    """ТаблицаЗначений.Найти (ValueTable.Find); у глобальных методов — без владельца."""
    ru, en = payload.get("name_ru", ""), payload.get("name_en", "")
    owner_ru, owner_en = payload.get("owner_ru", ""), payload.get("owner_en", "")
    if owner_ru and not payload.get("global_member"):
        ru = f"{owner_ru}.{ru}"
        en = f"{owner_en}.{en}" if owner_en and en else ""
    return f"{ru} ({en})" if en and en != ru else ru


def _kind(book_key: str, node_path: str) -> str:
    if _CATEGORY.search(node_path):
        return "category"
    folders = node_path.strip("/").split("/")[:-1]
    for folder in reversed(folders):
        if folder in _KIND_BY_FOLDER:
            return _KIND_BY_FOLDER[folder]
    if book_key == "shlang":
        return "language"
    if book_key == "shquery":
        return "query"
    if node_path.startswith("/objects/"):
        return "type"
    return "page"


def _owner(book: HelpBook, node: TreeNode) -> TreeNode | None:
    for parent in book.ancestors(node):
        if parent.path and not _CATEGORY.search(parent.path):
            return parent
    return None


def iter_entries(
    book: HelpBook, book_key: str, *, page_limit: int = 6000
) -> Iterator[HelpEntry]:
    """Записи справки по дереву книги: по одной на страницу."""
    seen: set[str] = set()
    for node in book.nodes.values():
        if not node.path or node.path in seen:
            continue
        html = book.page(node.path)
        if html is None:
            continue
        seen.add(node.path)
        kind = _kind(book_key, node.path)
        page = parse_page(html)
        entry = HelpEntry(
            book=book_key,
            path=node.path,
            kind=kind,
            name_ru=node.title_ru or page.title,
            name_en=node.title_en,
            summary=first_sentence(page.section("Описание") or page.section("")),
            availability=first_sentence(page.section("Доступность"), 300),
            syntax=first_sentence(page.section("Синтаксис"), 300),
            text=page.render(page_limit),
        )
        names = [n for n in (entry.name_ru, entry.name_en) if n]
        if kind in _KIND_BY_FOLDER.values():
            owner = _owner(book, node)
            if owner is not None:
                entry.owner_ru, entry.owner_en = owner.title_ru, owner.title_en
                owners = [o for o in (owner.title_ru, owner.title_en) if o]
                entry.keys = [f"{o}.{n}" for o in owners for n in names]
                if owner.path == _GLOBAL_CONTEXT:
                    entry.global_member = True
                    entry.keys += names
            else:
                entry.keys = list(names)
        elif kind != "category":
            entry.keys = list(names)
        entry.keys = sorted({normalize(key) for key in entry.keys})
        entry.names = sorted({normalize(name) for name in names})
        yield entry


def platform_version(settings: Settings) -> str:
    if settings.platform_version:
        return settings.platform_version
    for source in (settings.host_platform_dir, settings.platform_help_dir.as_posix()):
        match = _VERSION.search(source or "")
        if match:
            return match.group(0)
    return "?"


def _document(entry: HelpEntry, version: str) -> Document:
    payload = dict(entry.__dict__)
    payload["version"] = version
    names = " ".join(n for n in (entry.name_ru, entry.name_en) if n)
    owners = " ".join(n for n in (entry.owner_ru, entry.owner_en) if n)
    # Имена повторяем: совпадение по имени важнее совпадения в описании
    bm25 = f"{names} {names} {owners} {entry.summary} {entry.syntax} {entry.text[:1500]}"
    embed = f"{entry_label(payload)}. {entry.summary} {entry.syntax}".strip()
    point_id = str(uuid.uuid5(_UUID_NAMESPACE, f"{entry.book}:{entry.path}"))
    return Document(id=point_id, text=bm25, embed_text=embed, payload=payload)


@dataclass(frozen=True)
class ReindexReport:
    version: str
    books: dict[str, int]
    missing: tuple[str, ...]

    @property
    def total(self) -> int:
        return sum(self.books.values())

    def text(self) -> str:
        lines = [f"Справка платформы {self.version}: записей {self.total}."]
        lines += [f"- {book}: {count}" for book, count in self.books.items()]
        if self.missing:
            lines.append("Не найдены файлы: " + ", ".join(self.missing))
        return "\n".join(lines)


def make_embedder(settings: Settings) -> Embedder | None:
    if not settings.embeddings_url:
        return None
    return Embedder(
        settings.embeddings_url,
        settings.embeddings_model,
        settings.embeddings_api_key,
        query_prefix=settings.embeddings_query_prefix,
        document_prefix=settings.embeddings_document_prefix,
    )


class HelpService:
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
            self._index = SearchIndex(client, self.settings.help_collection, self._embedder)
        return self._index

    async def reindex(self, help_dir: Path | None = None) -> ReindexReport:
        help_dir = help_dir or self.settings.platform_help_dir
        version = platform_version(self.settings)
        documents: list[Document] = []
        counts: dict[str, int] = {}
        missing: list[str] = []
        for book_key in self.settings.help_books:
            path = help_dir / f"{book_key}_ru.hbk"
            if not path.is_file():
                missing.append(path.name)
                continue
            try:
                book = load_book(path)
            except (HbkError, OSError) as error:
                raise HelpError(f"не удалось прочитать {path.name}: {error}") from error
            limit = self.settings.max_answer_chars
            entries = list(iter_entries(book, book_key, page_limit=limit))
            counts[book_key] = len(entries)
            documents.extend(_document(entry, version) for entry in entries)
            log.info("%s: %d записей", path.name, len(entries))
        if not documents:
            raise HelpError(f"в {help_dir} нет файлов справки ({', '.join(missing)})")
        await self.index.rebuild(documents, keyword_fields=("keys", "names", "kind"))
        return ReindexReport(version=version, books=counts, missing=tuple(missing))

    async def search(self, query: str, kind: str | None = None) -> str:
        query = query.strip()
        if not query:
            raise HelpError("пустой запрос")
        if kind and kind not in KIND_NAMES:
            raise HelpError(f"неизвестный kind «{kind}». Допустимо: {', '.join(KIND_NAMES)}")
        where = None
        if kind:
            condition = models.FieldCondition(key="kind", match=models.MatchValue(value=kind))
            where = models.Filter(must=[condition])
        limit = self.settings.max_results
        hits = await self._call(self.index.search(query, limit=limit, where=where))
        if not hits:
            return f"По запросу «{query}» ничего не найдено. Попробуйте другие слова или имя типа."
        version = hits[0].get("version", "?")
        lines = [f"Справка платформы {version}, найдено {len(hits)}:"]
        for number, hit in enumerate(hits, 1):
            lines.append(f"{number}. {entry_label(hit)} — {KIND_NAMES.get(hit.get('kind'), '')}")
            if hit.get("summary"):
                lines.append(f"   {hit['summary']}")
            if hit.get("availability"):
                lines.append(f"   Доступность: {hit['availability']}")
            lines.append(f"   Подробно: {_get_call(hit)}")
        return "\n".join(lines)

    async def get(self, type_name: str, member: str | None = None) -> str:
        type_name = (type_name or "").strip()
        member = (member or "").strip() or None
        if not type_name:
            raise HelpError("укажите type — имя типа или глобального метода")
        key = normalize(f"{type_name}.{member}" if member else type_name)
        hits = await self._call(self.index.find("keys", key))
        if not hits:
            similar = await self._call(
                self.index.search(f"{type_name} {member or ''}", limit=self.settings.max_results)
            )
            asked = f"{type_name}.{member}" if member else type_name
            if not similar:
                return f"«{asked}» в справке не найдено."
            names = "; ".join(f"{entry_label(h)} ({_get_call(h)})" for h in similar)
            return f"«{asked}» в справке не найдено. Похожие: {names}"
        hits.sort(key=lambda h: (_KIND_ORDER.get(h.get("kind", ""), 99), h.get("path", "")))
        best = hits[0]
        result = best.get("text", "")
        others = [h for h in hits[1:] if h.get("path") != best.get("path")][:4]
        if others:
            listed = "; ".join(
                f"{entry_label(h)} — {KIND_NAMES.get(h.get('kind'), '')}" for h in others
            )
            result += f"\n\nЕщё с тем же именем: {listed}"
        return result

    async def classify(self, names: Iterable[str]) -> dict[str, str]:
        """Для проверки кода: имя → type | known | member | "" (нет в справке).

        type — тип платформы; known — глобальный метод, свойство или слово языка;
        member — метод или свойство какого-то типа (например, формы или объекта).
        """
        unique = sorted({normalize(name) for name in names if name})
        results = await gather_limited([self._classify_one(name) for name in unique])
        return dict(zip(unique, results, strict=True))

    async def _classify_one(self, name: str) -> str:
        fields = ["kind"]
        hits = await self._call(self.index.find("keys", name, limit=10, fields=fields))
        if any(hit.get("kind") == "type" for hit in hits):
            return "type"
        if hits:
            return "known"
        if await self._call(self.index.find("names", name, limit=1, fields=fields)):
            return "member"
        return ""

    async def version(self) -> str:
        sample = await self._call(self.index.sample())
        return str(sample.get("version", "?")) if sample else "?"

    async def _call(self, coroutine):
        try:
            return await coroutine
        except SearchError as error:
            message = str(error)
            raise HelpError(_NOT_INDEXED if "не создан" in message else message) from error


def _get_call(payload: dict[str, Any]) -> str:
    kind = payload.get("kind")
    member = kind in _KIND_BY_FOLDER.values() and not payload.get("global_member")
    if member and payload.get("owner_ru"):
        return f'help_get("{payload["owner_ru"]}", "{payload.get("name_ru", "")}")'
    return f'help_get("{payload.get("name_ru", "")}")'
