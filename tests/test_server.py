from __future__ import annotations

from pathlib import Path

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from onec_mcp import bsl_ls
from onec_mcp.bsl_ls import Diagnostic
from onec_mcp.config import Settings
from onec_mcp.server import build_server

pytestmark = pytest.mark.anyio


def _text(result) -> str:
    return "\n".join(item.text for item in result.content if getattr(item, "text", None))


async def test_tools_over_mcp(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_analyze(src_dir: Path, _settings: Settings) -> list[Diagnostic]:
        return [Diagnostic("Module.bsl", 2, 1, "error", "ParseError", "Ошибка разбора")]

    monkeypatch.setattr(bsl_ls, "analyze", fake_analyze)
    server = build_server(settings)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == {
            "check_code",
            "list_projects",
            "help_search",
            "help_get",
            "code_search",
            "find_callers",
        }
        assert all(tool.annotations.readOnlyHint is True for tool in tools.values())
        assert set(tools["help_get"].inputSchema["required"]) == {"type"}

        result = await client.call_tool("check_code", {"code": "Процедура Т(\nКонецПроцедуры"})
        assert "<код>:2:1 ParseError — Ошибка разбора" in _text(result)

        result = await client.call_tool("check_code", {})
        assert _text(result).startswith("Ошибка: Передайте ровно один параметр")

        result = await client.call_tool("list_projects", {})
        assert "- erp: C:/1c/dumps/erp/cf" in _text(result)

        # Qdrant в памяти пуст: справка не проиндексирована
        result = await client.call_tool("help_search", {"query": "таблица значений"})
        assert _text(result).startswith("Ошибка: справка не проиндексирована")
        result = await client.call_tool("help_get", {"type": "ТаблицаЗначений"})
        assert "reindex help" in _text(result)

        result = await client.call_tool("code_search", {"query": "НДС"})
        assert "reindex code" in _text(result)
        result = await client.call_tool("find_callers", {"method": "ОбщегоНазначения.СуммаНДС"})
        assert "reindex code" in _text(result)
        result = await client.call_tool("list_projects", {})
        assert "не проиндексирован" in _text(result)
