from __future__ import annotations

from onec_mcp.tx_check import check_module, check_transactions

OBJECT_MODULE = "C:/1c/dumps/erp/cf/Documents/Заказ/Ext/ObjectModule.bsl"

GOOD = """Процедура Провести() Экспорт
\tНачатьТранзакцию();
\tПопытка
\t\tБлокировка.Заблокировать();
\t\tВыборка = Запрос.Выполнить();
\t\tЗафиксироватьТранзакцию();
\tИсключение
\t\tОтменитьТранзакцию();
\t\tЗаписьЖурналаРегистрации("Ошибка", УровеньЖурналаРегистрации.Ошибка);
\t\tВызватьИсключение;
\tКонецПопытки;
КонецПроцедуры
"""

BAD = """Процедура ПередЗаписью(Отказ)
\tНачатьТранзакцию();
\tСообщить("x");
\tПопытка
\t\tВыборка = Запрос.Выполнить();
\t\tБлокировка.Заблокировать();
\t\tВопрос("Продолжить?", РежимДиалогаВопрос.ДаНет);
\t\tОбъект.Записать();
\tИсключение
\t\tСообщить("ошибка");
\t\tОтменитьТранзакцию();
\tКонецПопытки;
КонецПроцедуры
"""

NO_TRY_AND_LOCK_OUTSIDE = """Процедура А()
\tНачатьТранзакцию();
\tЗаписать();
\tЗафиксироватьТранзакцию();
КонецПроцедуры
Процедура Б()
\tНачатьТранзакцию();
\tБлокировка.Заблокировать();
\tПопытка
\t\tЗафиксироватьТранзакцию();
\tИсключение
\t\tОтменитьТранзакцию();
\t\tЗаписьЖурналаРегистрации("x");
\t\tВызватьИсключение;
\tКонецПопытки;
КонецПроцедуры
"""


def _codes(issues) -> list[tuple[int, str]]:
    return [(issue.line, issue.code) for issue in issues]


def test_standard_form_is_clean() -> None:
    assert check_module(OBJECT_MODULE, GOOD, object_module=True) == []


def test_every_rule_in_one_handler() -> None:
    issues = check_module(OBJECT_MODULE, BAD, object_module=True)
    assert _codes(issues) == [
        (2, "tx.in-write-handler"),
        (2, "tx.no-commit"),
        (3, "tx.code-before-try"),
        (6, "tx.lock-after-read"),
        (7, "tx.dialog-inside"),
        (8, "tx.commit-not-last"),
        (9, "tx.no-reraise"),
        (9, "tx.rollback-not-logged"),
        (10, "tx.code-before-rollback"),
    ]
    assert "ПередЗаписью" in issues[0].message
    assert "строка 5" in issues[3].message


def test_write_handler_only_in_object_module() -> None:
    codes = {issue.code for issue in check_module("<код>", BAD)}
    assert "tx.in-write-handler" not in codes
    # Путь модуля объекта узнаётся по подписи
    assert "tx.in-write-handler" in {i.code for i in check_transactions([(OBJECT_MODULE, BAD)])}


def test_no_try_and_lock_outside_try() -> None:
    assert _codes(check_module("m", NO_TRY_AND_LOCK_OUTSIDE)) == [
        (2, "tx.no-try"),
        (8, "tx.lock-outside-try"),
    ]


def test_comments_and_strings_are_ignored() -> None:
    text = (
        "Процедура В()\n"
        "\t// НачатьТранзакцию();\n"
        '\tТекст = "НачатьТранзакцию()";\n'
        "\tОбъект.НачатьТранзакцию();\n"
        "КонецПроцедуры\n"
    )
    assert check_module("m", text) == []


def test_english_keywords() -> None:
    text = (
        "Procedure Save()\n"
        "\tBeginTransaction();\n"
        "\tObject.Write();\n"
        "\tCommitTransaction();\n"
        "EndProcedure\n"
    )
    assert _codes(check_module("m", text)) == [(2, "tx.no-try")]
