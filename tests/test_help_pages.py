from __future__ import annotations

from help_fixture import FIND_PAGE

from onec_mcp.help_pages import first_sentence, parse_page


def test_parse_method_page() -> None:
    page = parse_page(FIND_PAGE)
    assert page.title == "ТаблицаЗначений.Найти (ValueTable.Find)"
    names = [name for name, _ in page.sections]
    assert names == ["Синтаксис", "Параметры", "Описание", "Доступность", "Пример"]
    assert page.section("Синтаксис") == "Найти(<Значение>, <Колонки>)"
    assert page.section("Параметры").splitlines() == [
        "<Значение> (обязательный)",
        "Тип: Произвольный.",
        "Что ищем.",
    ]
    assert page.section("Доступность") == "Сервер, толстый клиент."
    # Отступы в примере сохраняются
    assert page.section("Пример").splitlines() == [
        "Если Истина Тогда",
        "    Стр = Т.Найти(1);",
        "КонецЕсли;",
    ]
    # Повтор заголовка (V8SH_title, V8SH_heading) не попадает в текст
    assert "ТаблицаЗначений (ValueTable)" not in page.render(10_000)


def test_render_limit() -> None:
    page = parse_page(FIND_PAGE)
    text = page.render(60)
    assert text.startswith("ТаблицаЗначений.Найти")
    assert text.endswith("(страница обрезана)")
    assert len(text) < 100


def test_first_sentence() -> None:
    assert first_sentence("Первая строка.\nВторая.") == "Первая строка."
    assert first_sentence("а" * 300, 10) == "а" * 9 + "…"
    assert first_sentence("") == ""
