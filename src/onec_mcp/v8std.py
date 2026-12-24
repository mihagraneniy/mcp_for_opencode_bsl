"""Стандарты разработки v8std (github.com/zeegin/v8std) через наш сервер.

v8std — отдельный MCP-сервер в соседнем контейнере. Мы вызываем его инструменты как
MCP-клиент и отдаём модели короткий текст вместо полного JSON.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

SEARCH_TYPES = ("standard", "diagnostic", "fix", "pattern", "service")
TYPE_NAMES = {
    "standard": "стандарт",
    "diagnostic": "диагностика",
    "fix": "исправление",
    "pattern": "приём",
    "service": "служебная",
}
_DESCRIPTION_LIMIT = 300

Caller = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class V8stdError(Exception):
    """Ошибка обращения к v8std, текст которой можно показать модели."""


class V8stdClient:
    def __init__(self, url: str, *, timeout: float = 60.0, caller: Caller | None = None) -> None:
        self.url = url
        self.timeout = timeout
        # В тестах вызов подменяется, чтобы не поднимать настоящий v8std
        self._caller = caller or self._call_remote

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._caller(tool, arguments)
        except V8stdError:
            raise
        except Exception as error:
            raise V8stdError(f"сервер стандартов v8std недоступен ({self.url}): {error}") from error

    async def _call_remote(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with streamablehttp_client(self.url, timeout=self.timeout) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
        texts = [item.text for item in result.content if getattr(item, "text", None)]
        if result.isError:
            raise V8stdError("v8std: " + (" ".join(texts) or "ошибка без описания"))
        if isinstance(result.structuredContent, dict):
            return result.structuredContent
        try:
            data = json.loads(texts[0]) if texts else {}
        except json.JSONDecodeError as error:
            raise V8stdError("v8std вернул ответ не в формате JSON") from error
        return data if isinstance(data, dict) else {"result": data}


def _short(text: Any, limit: int = _DESCRIPTION_LIMIT) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _entry(number: int, entry: dict[str, Any]) -> list[str]:
    kind = TYPE_NAMES.get(entry.get("type", ""), entry.get("type", ""))
    lines = [f"{number}. {entry.get('title', '')} [{kind}] — id: {entry.get('id', '')}"]
    if entry.get("description"):
        lines.append(f"   {_short(entry['description'])}")
    if entry.get("url"):
        lines.append(f"   {entry['url']}")
    return lines


def _related_line(items: list[dict[str, Any]], limit: int = 8) -> str:
    names = [f"{r.get('title', '')} ({r.get('id', '')})" for r in items[:limit]]
    return "Связанные: " + "; ".join(names) if names else ""


class V8stdService:
    def __init__(self, client: V8stdClient, *, max_results: int, max_chars: int) -> None:
        self.client = client
        self.max_results = max_results
        self.max_chars = max_chars

    async def search(
        self, query: str, types: list[str] | None = None, limit: int | None = None
    ) -> str:
        query = query.strip()
        if not query:
            raise V8stdError("пустой запрос")
        unknown = [t for t in types or [] if t not in SEARCH_TYPES]
        if unknown:
            allowed = ", ".join(SEARCH_TYPES)
            raise V8stdError(f"неизвестные types: {', '.join(unknown)}. Допустимо: {allowed}")
        limit = max(1, min(limit or self.max_results, 10))
        data = await self.client.call(
            "v8std_search", {"query": query, "limit": limit, "types": types or None}
        )
        results = data.get("results") or []
        if not results:
            return f"В стандартах v8std по запросу «{query}» ничего не найдено."
        total = data.get("total", len(results))
        lines = [f"Стандарты v8std, найдено {total}, показано {len(results)}:"]
        for number, entry in enumerate(results, 1):
            lines += _entry(number, entry)
        lines.append(f'Текст страницы: v8std_get_page("{results[0].get("id", "")}")')
        return "\n".join(lines)

    async def get_page(self, page: str) -> str:
        page = page.strip()
        if not page:
            raise V8stdError("укажите id, псевдоним или адрес страницы")
        body_limit = max(1000, min(self.max_chars, 30000))
        data = await self.client.call(
            "v8std_get_page", {"id_or_alias_or_url": page, "body_limit": body_limit}
        )
        if not data.get("found"):
            candidates = data.get("candidates") or []
            if not candidates:
                return f"Страница «{page}» в v8std не найдена."
            names = "; ".join(f"{c.get('title', '')} ({c.get('id', '')})" for c in candidates)
            return f"Страница «{page}» в v8std не найдена. Похожие: {names}"
        item = data.get("page") or {}
        lines = [f"# {item.get('title', '')} (id: {item.get('id', '')})"]
        if item.get("description"):
            lines.append(_short(item["description"], 500))
        if item.get("url"):
            lines.append(item["url"])
        lines += ["", str(item.get("body_markdown", "")).strip()]
        related = _related_line(item.get("related") or [])
        if related:
            lines += ["", related]
        return "\n".join(lines)

    async def get_related(self, page: str, relations: list[str] | None = None) -> str:
        data = await self.client.call(
            "v8std_get_related",
            {"id_or_alias_or_url": page.strip(), "relations": relations or None, "limit": 10},
        )
        if not data.get("found"):
            return f"Страница «{page}» в v8std не найдена."
        related = data.get("related") or []
        if not related:
            return f"У страницы «{data.get('title', page)}» нет связанных страниц."
        lines = [f"Связано с «{data.get('title', page)}»:"]
        for item in related:
            kind = item.get("relation", "")
            lines.append(f"- [{kind}] {item.get('title', '')} — id: {item.get('id', '')}")
        return "\n".join(lines)

    async def explain_snippet(self, snippet: str, language: str = "auto") -> str:
        if not snippet.strip():
            raise V8stdError("пустой фрагмент кода")
        if language not in ("auto", "bsl", "sdbl"):
            raise V8stdError("language: auto, bsl или sdbl")
        data = await self.client.call(
            "v8std_explain_snippet",
            {"snippet": snippet, "language": language, "limit": self.max_results * 2},
        )
        diagnostics = data.get("diagnostics") or []
        standards = data.get("standards") or []
        if not diagnostics and not standards:
            return "v8std не нашёл подходящих стандартов и диагностик для этого фрагмента."
        lines = ["Что проверить по стандартам v8std (подбор по признакам, не анализ кода):"]
        for title, entries in (("Диагностики", diagnostics), ("Стандарты", standards)):
            if entries:
                lines += ["", f"{title}:"]
                for number, entry in enumerate(entries, 1):
                    lines += _entry(number, entry)
        return "\n".join(lines)

    async def explain_diagnostics(self, codes: list[str]) -> str:
        codes = [code.strip() for code in codes if code and code.strip()]
        if not codes:
            raise V8stdError("передайте коды диагностик, например bslls:LineLength или АПК:361")
        data = await self.client.call("v8std_explain_diagnostics", {"codes": codes[:100]})
        lines: list[str] = []
        for item in data.get("diagnostics") or []:
            lines.append(f"- {item.get('id', '')}: {item.get('title', '')}")
            if item.get("url"):
                lines.append(f"  {item['url']}")
            standards = [s.get("title", "") for s in item.get("standards") or []][:3]
            if standards:
                lines.append("  Стандарты: " + "; ".join(standards))
        unknown = [u.get("code", "") for u in data.get("unknown_codes") or []]
        if unknown:
            lines.append("Неизвестные коды: " + ", ".join(unknown))
        if not lines:
            return "v8std ничего не знает об этих кодах."
        return "Диагностики по v8std:\n" + "\n".join(lines)
