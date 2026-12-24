from __future__ import annotations

from typing import Any

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from onec_mcp.config import Settings
from onec_mcp.server import build_server
from onec_mcp.v8std import V8stdClient, V8stdError, V8stdService

pytestmark = pytest.mark.anyio

ENTRY = {
    "id": "std-modal",
    "type": "standard",
    "title": "Модальные окна",
    "description": "Не используйте модальные окна   в веб-клиенте.",
    "url": "https://v8std.ru/std/modal/",
}
RESPONSES: dict[str, dict[str, Any]] = {
    "v8std_search": {"results": [ENTRY], "total": 3},
    "v8std_get_page": {
        "found": True,
        "page": {
            **ENTRY,
            "body_markdown": "## Правило\nИспользуйте асинхронные методы.",
            "related": [{"id": "bslls-modal", "title": "Использование модальности"}],
        },
    },
    "v8std_get_related": {
        "found": True,
        "title": "Модальные окна",
        "related": [{"relation": "diagnostic", "id": "bslls-modal", "title": "Модальность"}],
    },
    "v8std_explain_snippet": {"diagnostics": [ENTRY | {"type": "diagnostic"}], "standards": []},
    "v8std_explain_diagnostics": {
        "diagnostics": [
            {
                "id": "bslls:LineLength",
                "title": "Длина строки",
                "url": "https://v8std.ru/d/line/",
                "standards": [{"title": "Тексты модулей"}],
            }
        ],
        "unknown_codes": [{"code": "bslls:нет"}],
    },
}


class FakeV8std:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, arguments))
        return RESPONSES[tool]


@pytest.fixture
def fake() -> FakeV8std:
    return FakeV8std()


def _service(caller) -> V8stdService:
    client = V8stdClient("http://v8std:8000/mcp", caller=caller)
    return V8stdService(client, max_results=5, max_chars=6000)


@pytest.fixture
def service(fake: FakeV8std) -> V8stdService:
    return _service(fake)


async def test_search(service: V8stdService, fake: FakeV8std) -> None:
    text = await service.search("модальные окна", types=["standard"])
    assert fake.calls[-1] == (
        "v8std_search",
        {"query": "модальные окна", "limit": 5, "types": ["standard"]},
    )
    assert text.splitlines() == [
        "Стандарты v8std, найдено 3, показано 1:",
        "1. Модальные окна [стандарт] — id: std-modal",
        "   Не используйте модальные окна в веб-клиенте.",
        "   https://v8std.ru/std/modal/",
        'Текст страницы: v8std_get_page("std-modal")',
    ]
    with pytest.raises(V8stdError, match="неизвестные types"):
        await service.search("x", types=["article"])


async def test_get_page_and_related(service: V8stdService, fake: FakeV8std) -> None:
    text = await service.get_page("std-modal")
    assert fake.calls[-1][1] == {"id_or_alias_or_url": "std-modal", "body_limit": 6000}
    assert text.startswith("# Модальные окна (id: std-modal)")
    assert "Используйте асинхронные методы." in text
    assert text.endswith("Связанные: Использование модальности (bslls-modal)")

    text = await service.get_related("std-modal")
    assert "- [diagnostic] Модальность — id: bslls-modal" in text


async def test_explain(service: V8stdService) -> None:
    text = await service.explain_snippet("Предупреждение(1);")
    assert "Диагностики:" in text and "[диагностика]" in text
    text = await service.explain_diagnostics(["bslls:LineLength", " ", "bslls:нет"])
    assert "- bslls:LineLength: Длина строки" in text
    assert "Стандарты: Тексты модулей" in text
    assert "Неизвестные коды: bslls:нет" in text


async def test_unavailable() -> None:
    async def broken(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise ConnectionError("connection refused")

    service = _service(broken)
    with pytest.raises(V8stdError, match="v8std недоступен"):
        await service.search("модальные окна")


def _text(result) -> str:
    return "\n".join(item.text for item in result.content if getattr(item, "text", None))


async def test_tools_through_one_server(settings: Settings, fake: FakeV8std) -> None:
    server = build_server(settings, v8std_client=V8stdClient("http://v8std:8000/mcp", caller=fake))
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert {
            "v8std_search",
            "v8std_get_page",
            "v8std_get_related",
            "v8std_explain_snippet",
            "v8std_explain_diagnostics",
            "check_code",
            "code_search",
        } <= names
        result = await client.call_tool("v8std_search", {"query": "модальные окна"})
        assert "1. Модальные окна [стандарт]" in _text(result)
        result = await client.call_tool("v8std_explain_diagnostics", {"codes": []})
        assert _text(result).startswith("Ошибка: передайте коды диагностик")
