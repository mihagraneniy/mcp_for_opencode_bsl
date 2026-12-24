from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import pytest
from help_fixture import write_help_dir
from qdrant_client import AsyncQdrantClient

from onec_mcp.bsl_ls import Diagnostic
from onec_mcp.check import CODE_LABEL, run_check
from onec_mcp.config import Settings
from onec_mcp.help import HelpError, HelpService
from onec_mcp.platform_check import check_platform, exported_names, global_module_exports, lex, scan

pytestmark = pytest.mark.anyio

MODULE = """#Область Служебные
&НаСервере
Процедура Заполнить(Знач Таблица) Экспорт
    // Сообщить(\"в комментарии\") не вызов
    Текст = \"строка с Вызов() внутри
    |и \"\"кавычками\"\" Новый Фантом\";
    Дата = '20240101';
    Если (Таблица.Количество() > 0) Тогда
        Сообщить(Текст);
    КонецЕсли;
    Т = Новый ТаблицаЗначений;
    Ф = Новый НетТакогоТипа(1);
    Д = Новый(\"Массив\");
    Помощник(Т);
    ВыдуманныйМетод(Т, 1);
КонецПроцедуры

Функция Помощник(Т)
    Возврат Т.Найти(1);
КонецФункции
#КонецОбласти
"""


def test_lex_skips_comments_strings_dates_directives() -> None:
    tokens = lex(MODULE)
    words = [t.value for t in tokens if t.kind == "id"]
    assert "Область" not in words and "НаСервере" not in words
    assert "Вызов" not in words and "Фантом" not in words
    assert words.count("Сообщить") == 1
    first = next(t for t in tokens if t.value == "Сообщить")
    assert (first.line, first.column) == (9, 9)
    # Многострочная строка — один токен, номера строк после неё верные
    assert next(t for t in tokens if t.value == "Дата").line == 7


def test_scan() -> None:
    result = scan(MODULE)
    assert result.defined == {"заполнить", "помощник"}
    assert [n for n, _, _ in result.calls] == ["Сообщить", "Помощник", "ВыдуманныйМетод"]
    assert [n for n, _, _ in result.news] == ["ТаблицаЗначений", "НетТакогоТипа"]


def test_exported_names() -> None:
    text = (
        "Функция Видна(А,\n  Б = 1) Экспорт\nКонецФункции\n"
        "Процедура Скрыта() \nКонецПроцедуры\n"
        "Асинх Процедура Асинхронная() Export\nКонецПроцедуры"
    )
    assert exported_names(text) == {"видна", "асинхронная"}


def _common_module(root: Path, name: str, is_global: bool, code: str) -> None:
    modules = root / "CommonModules"
    (modules / name / "Ext").mkdir(parents=True)
    flag = "true" if is_global else "false"
    (modules / f"{name}.xml").write_text(
        f"<MetaDataObject><CommonModule><Properties><Name>{name}</Name>"
        f"<Global>{flag}</Global></Properties></CommonModule></MetaDataObject>",
        encoding="utf-8",
    )
    (modules / name / "Ext" / "Module.bsl").write_text(code, encoding="utf-8-sig")


def test_global_module_exports(tmp_path: Path) -> None:
    _common_module(tmp_path, "Глобальный", True, "Функция ИзГлобального() Экспорт\nКонецФункции")
    _common_module(tmp_path, "Обычный", False, "Функция ИзОбычного() Экспорт\nКонецФункции")
    assert global_module_exports(tmp_path) == {"изглобального"}
    assert global_module_exports(tmp_path / "нет") == set()


class FakeLookup:
    def __init__(self, classes: dict[str, str]) -> None:
        self.classes = classes
        self.asked: set[str] = set()

    async def classify(self, names: Iterable[str]) -> dict[str, str]:
        self.asked = set(names)
        return {name: self.classes.get(name, "") for name in self.asked}

    async def version(self) -> str:
        return "8.5.0.1"


async def test_check_platform_with_fake_lookup() -> None:
    lookup = FakeLookup({"сообщить": "known", "таблицазначений": "type"})
    report = await check_platform([("m.bsl", MODULE)], lookup)
    # Свои процедуры в справке не ищем
    assert "помощник" not in lookup.asked
    assert [(i.line, i.message) for i in report.issues] == [
        (12, "Новый НетТакогоТипа: такого типа нет в справке платформы"),
        (15, "ВыдуманныйМетод(): нет ни в справке платформы, ни в модуле"),
    ]
    assert report.version == "8.5.0.1"


async def test_check_platform_known_from_global_modules() -> None:
    lookup = FakeLookup({"сообщить": "known", "таблицазначений": "type"})
    report = await check_platform(
        [("m.bsl", MODULE)], lookup, known={"выдуманныйметод"}, project_used=True
    )
    assert [i.line for i in report.issues] == [12]


class FailingLookup(FakeLookup):
    async def classify(self, names: Iterable[str]) -> dict[str, str]:
        raise HelpError("справка не проиндексирована")


async def no_diagnostics(src_dir: Path, settings: Settings) -> list[Diagnostic]:
    return []


@pytest.fixture
async def help_service(settings: Settings, tmp_path: Path) -> HelpService:
    service = HelpService(
        replace(settings, platform_help_dir=write_help_dir(tmp_path / "bin")),
        client=AsyncQdrantClient(location=":memory:"),
    )
    await service.reindex()
    return service


async def test_classify(help_service: HelpService) -> None:
    classes = await help_service.classify(
        ["ТаблицаЗначений", "Сообщить", "Найти", "Для Каждого Цикл", "Выдумка"]
    )
    assert classes == {
        "таблицазначений": "type",
        "сообщить": "known",
        "найти": "member",
        "для каждого цикл": "known",
        "выдумка": "",
    }
    assert await help_service.version() == "8.5.0.1"


async def test_check_code_level2(settings: Settings, help_service: HelpService) -> None:
    code = (
        "Процедура Т()\n"
        "    Сообщить(\"Привет\");\n"
        "    Т = Новый ТаблицаЗначений;\n"
        "    Найти(1);\n"
        "    СообщитьВсем(1);\n"
        "    Х = Новый Выдумка;\n"
        "КонецПроцедуры"
    )
    result = await run_check(
        code=code, path=None, project=None, settings=settings,
        analyzer=no_diagnostics, lookup=help_service,
    )
    assert result.errors == 0
    assert "Платформа (по справке 8.5.0.1): предупреждений 2." in result.text
    assert f"- {CODE_LABEL}:5:5 — СообщитьВсем(): нет ни в справке платформы" in result.text
    assert f"- {CODE_LABEL}:6:15 — Новый Выдумка: такого типа нет" in result.text
    assert "help_search" in result.text


async def test_check_code_level2_global_module(
    settings: Settings, help_service: HelpService
) -> None:
    dump = Path(settings.projects_root) / "erp" / "cf"
    code = "Процедура СообщитьВсем(Т) Экспорт\nКонецПроцедуры"
    _common_module(dump, "ГлобальныйМодуль", True, code)
    result = await run_check(
        code="СообщитьВсем(1);", path=None, project="erp", settings=settings,
        analyzer=no_diagnostics, lookup=help_service,
    )
    assert "предупреждений 0." in result.text


async def test_check_code_level2_skipped(settings: Settings) -> None:
    result = await run_check(
        code="Выдумка();", path=None, project=None, settings=settings,
        analyzer=no_diagnostics, lookup=FailingLookup({}),
    )
    assert "Проверка по справке платформы пропущена: справка не проиндексирована" in result.text


async def test_check_dir_level2(settings: Settings, help_service: HelpService) -> None:
    module = Path(settings.projects_root) / "erp" / "cf" / "Catalogs" / "Товары" / "Ext"
    module.mkdir(parents=True)
    (module / "ObjectModule.bsl").write_text("Выдумка();\n", encoding="utf-8-sig")
    result = await run_check(
        code=None, path="Catalogs", project="erp", settings=settings,
        analyzer=no_diagnostics, lookup=help_service,
    )
    expected = "- C:/1c/dumps/erp/cf/Catalogs/Товары/Ext/ObjectModule.bsl:1:1 — Выдумка()"
    assert expected in result.text
