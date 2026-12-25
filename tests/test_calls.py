from __future__ import annotations

from onec_mcp.bsl_modules import parse_methods
from onec_mcp.calls import EXPRESSION, MethodLocator, find_calls, line_text

TEXT = """Перем Кэш;
Кэш = Загрузить();

Процедура Обработать(Данные) Экспорт
\t// Обработать(Данные)
\tСообщение = "Обработать()";
\tРезультат = ОбщегоНазначения.Значение(Данные);
\tТаблица = Новый ТаблицаЗначений();
\tЗапрос.Выполнить().Выбрать();
\tОбработать(Данные);
КонецПроцедуры
"""


def test_find_calls_skips_definitions_comments_strings_and_new() -> None:
    calls = [(c.name, c.qualifier, c.line) for c in find_calls(TEXT)]
    assert calls == [
        ("Загрузить", "", 2),
        ("Значение", "общегоназначения", 7),
        ("Выполнить", "запрос", 9),
        ("Выбрать", EXPRESSION, 9),
        ("Обработать", "", 10),
    ]


def test_find_calls_by_names() -> None:
    names = {"обработать", "значение"}
    assert [c.name for c in find_calls(TEXT, names)] == ["Значение", "Обработать"]


def test_method_locator_and_line_text() -> None:
    locator = MethodLocator(parse_methods(TEXT, body_limit=0))
    assert locator.at(2) == ""
    assert locator.at(7) == "Обработать"
    assert locator.at(11) == "Обработать"
    lines = TEXT.split("\n")
    assert line_text(lines, 7) == "Результат = ОбщегоНазначения.Значение(Данные);"
    assert line_text(["x" * 300], 1).endswith("…")
    assert line_text(lines, 99) == ""


def test_owner_chain() -> None:
    # M-12: вся цепочка перед методом, чтобы Справочники.X и Документы.X различались
    text = (
        "Справочники.Товары.Удалить(1);\nДокументы.Товары.Удалить(1);\n"
        "Получить().Товары.Удалить(1);\nУдалить(1);\n"
    )
    calls = [(c.qualifier, c.owner) for c in find_calls(text)]
    assert calls == [
        ("товары", "справочники.товары"),
        ("товары", "документы.товары"),
        ("", ""),
        (EXPRESSION, EXPRESSION),
        ("", ""),
    ]
