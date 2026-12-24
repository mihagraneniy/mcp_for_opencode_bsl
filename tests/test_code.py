from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from qdrant_client import AsyncQdrantClient

from onec_mcp.code import CodeError, CodeService
from onec_mcp.config import Settings

pytestmark = pytest.mark.anyio


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig")


@pytest.fixture
def code_settings(settings: Settings) -> Settings:
    root = Path(settings.projects_root)
    erp = root / "erp" / "cf"
    _write(
        erp,
        "CommonModules/ОбщегоНазначения/Ext/Module.bsl",
        "#Область ПрограммныйИнтерфейс\n\n"
        "// Рассчитывает сумму НДС по ставке.\n"
        "Функция СуммаНДС(Сумма, Ставка) Экспорт\n"
        "    Возврат Сумма * Ставка / 100;\n"
        "КонецФункции\n\n"
        "#КонецОбласти\n",
    )
    _write(
        erp,
        "Documents/Реализация/Ext/ObjectModule.bsl",
        "Процедура ОбработкаПроведения(Отказ, Режим)\n"
        "    Движения.Продажи.Записывать = Истина;\n"
        "    // СуммаНДС(1, 2)\n"
        "    Сумма = ОбщегоНазначения.СуммаНДС(100, 20);\n"
        "КонецПроцедуры\n",
    )
    _write(
        erp,
        "Documents/Реализация/Forms/ФормаДокумента/Ext/Form/Module.bsl",
        "&НаКлиенте\nПроцедура ТоварыПриИзменении(Элемент)\n"
        "    ПересчитатьИтоги();\nКонецПроцедуры\n",
    )
    _write(
        root / "erp" / "ext" / "Доработки",
        "CommonModules/ДоработкиСервер/Ext/Module.bsl",
        "// Печать этикеток товаров.\nПроцедура ПечатьЭтикеток() Экспорт\n"
        "    Итог = СуммаНДС(1, 2);\nКонецПроцедуры\n",
    )
    _write(
        root / "bp" / "cf",
        "CommonModules/Бухгалтерия/Ext/Module.bsl",
        "// Расчёт НДС для бухгалтерии.\nФункция НДСБухгалтерии() Экспорт\nКонецФункции\n",
    )
    projects_file = Path(settings.projects_file)
    projects_file.write_text(
        "projects:\n"
        "  - name: erp\n    path: erp/cf\n    extensions:\n      - erp/ext/Доработки\n"
        "  - name: bp\n    path: bp/cf\n",
        encoding="utf-8",
    )
    return settings


@pytest.fixture
async def service(code_settings: Settings) -> CodeService:
    service = CodeService(code_settings, client=AsyncQdrantClient(location=":memory:"))
    reports = await service.reindex()
    assert [r.text() for r in reports] == [
        "Проект erp: модулей 4, процедур и функций 4, мест вызова 2.",
        "Проект bp: модулей 1, процедур и функций 1, мест вызова 0.",
    ]
    return service


async def test_search_in_project(service: CodeService) -> None:
    text = await service.search("сумма НДС по ставке", project="erp")
    lines = text.splitlines()
    assert lines[0].startswith("Код в проекте erp, найдено")
    assert lines[1] == (
        "1. ОбщийМодуль.ОбщегоНазначения.Модуль.СуммаНДС [программный интерфейс]"
    )
    assert lines[2] == "   Функция СуммаНДС(Сумма, Ставка) Экспорт"
    assert lines[3] == "   Рассчитывает сумму НДС по ставке."
    assert lines[4] == (
        "   C:/1c/dumps/erp/cf/CommonModules/ОбщегоНазначения/Ext/Module.bsl:4-6"
    )
    assert "Бухгалтерии" not in text


async def test_search_all_projects_and_module_filter(service: CodeService) -> None:
    text = await service.search("НДС")
    assert "во всех проектах" in text
    assert "bp: ОбщийМодуль.Бухгалтерия.Модуль.НДСБухгалтерии" in text
    assert "erp: ОбщийМодуль.ОбщегоНазначения.Модуль.СуммаНДС" in text

    text = await service.search(
        "итоги изменение товаров", project="erp", module="Документ.Реализация"
    )
    assert "Документ.Реализация.Форма.ФормаДокумента.МодульФормы.ТоварыПриИзменении" in text
    assert "[&НаКлиенте]" in text
    assert "ОбщегоНазначения" not in text

    text = await service.search("этикетки", project="erp")
    assert "[Доработки] ОбщийМодуль.ДоработкиСервер.Модуль.ПечатьЭтикеток" in text


async def test_callers_of_common_module_method(service: CodeService) -> None:
    text = await service.callers("ОбщегоНазначения.СуммаНДС", project="erp")
    assert text.splitlines()[:3] == [
        "Вызовы ОбщегоНазначения.СуммаНДС в проекте erp: найдено 1, показано 1.",
        "1. Документ.Реализация.МодульОбъекта → ОбработкаПроведения: "
        "Сумма = ОбщегоНазначения.СуммаНДС(100, 20);",
        "   C:/1c/dumps/erp/cf/Documents/Реализация/Ext/ObjectModule.bsl:4",
    ]
    # Модуль можно передать отдельно и полным именем
    same = await service.callers("СуммаНДС", module="ОбщийМодуль.ОбщегоНазначения")
    assert "найдено 1" in same and "ПечатьЭтикеток" not in same


async def test_callers_by_name_everywhere(service: CodeService) -> None:
    text = await service.callers("суммандс")
    assert "во всех проектах: найдено 2" in text
    assert (
        "2. erp: [Доработки] ОбщийМодуль.ДоработкиСервер.Модуль → ПечатьЭтикеток: "
        "Итог = СуммаНДС(1, 2);"
    ) in text
    assert "укажите module" in text
    assert "Не видны вызовы по строке" in text


async def test_callers_not_found(service: CodeService) -> None:
    text = await service.callers("ПечатьЭтикеток", project="erp")
    assert text.startswith("Вызовов ПечатьЭтикеток в проекте erp не найдено.")
    with pytest.raises(CodeError, match="укажите имя"):
        await service.callers(" ")


async def test_reindex_one_project_keeps_others(service: CodeService) -> None:
    (report,) = await service.reindex("bp")
    assert report.methods == 1
    assert await service.counts() == {"erp": 4, "bp": 1}


async def test_errors(service: CodeService, code_settings: Settings) -> None:
    with pytest.raises(CodeError, match="пустой запрос"):
        await service.search(" ")
    with pytest.raises(CodeError, match="не найден"):
        await service.search("НДС", project="нет")
    with pytest.raises(CodeError, match="не найден"):
        await service.reindex("нет")
    assert "ничего не найдено" in await service.search("абракадабра", project="erp")


async def test_not_indexed(code_settings: Settings) -> None:
    service = CodeService(code_settings, client=AsyncQdrantClient(location=":memory:"))
    with pytest.raises(CodeError, match="reindex code"):
        await service.search("НДС")
    with pytest.raises(CodeError, match="reindex code"):
        await service.callers("СуммаНДС")
    assert await service.counts() == {"erp": 0, "bp": 0}


async def test_no_projects(settings: Settings, tmp_path: Path) -> None:
    empty = replace(settings, projects_file=tmp_path / "нет.yaml")
    service = CodeService(empty, client=AsyncQdrantClient(location=":memory:"))
    with pytest.raises(CodeError, match="проекты не настроены"):
        await service.search("НДС")
