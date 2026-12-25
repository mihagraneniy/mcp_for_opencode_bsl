"""Полнота find_callers: менеджеры объектов, вызовы через переменную, предел чтения (M-12)."""

from __future__ import annotations

from pathlib import Path

import pytest
from qdrant_client import AsyncQdrantClient

from onec_mcp import code as code_module
from onec_mcp.code import CodeService
from onec_mcp.config import Settings

pytestmark = pytest.mark.anyio

MANAGER = (
    "Процедура УдалитьПоОснованию(Основание) Экспорт\nКонецПроцедуры\n\n"
    "Процедура Пересчитать() Экспорт\nКонецПроцедуры\n"
)
SERVICE = (
    "Процедура Очистить(Основание) Экспорт\n"
    "\tСправочники.Товары.УдалитьПоОснованию(Основание);\n"
    "\tДокументы.Товары.УдалитьПоОснованию(Основание);\n"
    "\tМенеджер = Справочники.Товары;\n"
    "\tМенеджер.УдалитьПоОснованию(Основание);\n"
    "\tМенеджер.Пересчитать();\n"
    "\tПолучить().УдалитьПоОснованию(Основание);\n"
    "КонецПроцедуры\n"
)


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig")


@pytest.fixture
async def service(settings: Settings) -> CodeService:
    root = Path(settings.projects_root)
    for name in ("crm", "crm2"):
        dump = root / name
        _write(dump, "Catalogs/Товары/Ext/ManagerModule.bsl", MANAGER)
        _write(dump, "Documents/Товары/Ext/ManagerModule.bsl", MANAGER)
        _write(dump, "CommonModules/Сервис.xml", "<MetaDataObject/>")
        _write(dump, "CommonModules/Сервис/Ext/Module.bsl", SERVICE)
    Path(settings.projects_file).write_text(
        "projects:\n  - name: crm\n    path: crm\n  - name: crm2\n    path: crm2\n",
        encoding="utf-8",
    )
    service = CodeService(settings, client=AsyncQdrantClient(location=":memory:"))
    await service.reindex()
    return service


async def test_manager_kind_is_not_confused(service: CodeService) -> None:
    text = await service.callers("УдалитьПоОснованию", module="Справочник.Товары", project="crm")
    assert "Вызовы Справочник.Товары.УдалитьПоОснованию в проекте crm: найдено 1" in text
    assert "Справочники.Товары.УдалитьПоОснованию(Основание);" in text
    assert "Документы.Товары.УдалитьПоОснованию" not in text
    # Менеджер.… и Получить().… — через переменную или выражение, модуль не определён
    assert "Ещё 2 вызовов УдалитьПоОснованию через переменную или выражение" in text
    assert "Менеджер.УдалитьПоОснованию(Основание);" in text

    other = await service.callers("Документы.Товары.УдалитьПоОснованию", project="crm")
    assert "найдено 1" in other
    assert "Документы.Товары.УдалитьПоОснованию(Основание);" in other


async def test_only_indirect_calls_are_not_reported_as_missing(service: CodeService) -> None:
    text = await service.callers("Пересчитать", module="Справочник.Товары", project="crm")
    assert "не найдено" not in text
    assert text.startswith("Прямых вызовов Справочник.Товары.Пересчитать в проекте crm нет.")
    assert "Менеджер.Пересчитать();" in text


async def test_project_is_filtered_in_the_index(
    service: CodeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Предел чтения: без фильтра в запросе места второго проекта терялись бы молча
    monkeypatch.setattr(code_module, "_CALLS_SCAN", 1)
    text = await service.callers("Пересчитать", project="crm2")
    assert "в проекте crm2: найдено 1" in text
    assert "это предел" in text
