from __future__ import annotations

from pathlib import Path

from onec_mcp.bsl_modules import describe_module, parse_methods

MODULE = """\ufeff#Область ПрограммныйИнтерфейс

// Рассчитывает сумму НДС.
//
// Параметры:
//   Сумма - Число
//
Функция СуммаНДС(Сумма,
        Ставка = 20) Экспорт // ставка по умолчанию
    Возврат Сумма * Ставка / 100;
КонецФункции

#КонецОбласти

#Область СлужебныеПроцедурыИФункции

&НаСервере
Асинх Процедура Пересчитать()
    // внутри
КонецПроцедуры

#КонецОбласти
"""


def test_parse_methods() -> None:
    first, second = parse_methods(MODULE)
    assert first.name == "СуммаНДС"
    assert first.signature == "Функция СуммаНДС(Сумма, Ставка = 20) Экспорт"
    assert (first.line, first.end_line) == (8, 11)
    assert first.export and first.api
    assert first.comment.splitlines()[0] == "Рассчитывает сумму НДС."
    assert first.region == "ПрограммныйИнтерфейс"
    assert first.body.strip() == "Возврат Сумма * Ставка / 100;"

    assert second.name == "Пересчитать"
    assert second.annotation == "НаСервере"
    assert second.region == "СлужебныеПроцедурыИФункции"
    assert not second.export and not second.api
    assert second.comment == ""
    assert (second.line, second.end_line) == (18, 20)


def test_unfinished_method() -> None:
    (method,) = parse_methods("Процедура Т()\n  А = 1;")
    assert method.end_line == 2


def test_describe_module() -> None:
    root = Path("/dump")
    info = describe_module(root, root / "CommonModules/ОбщегоНазначения/Ext/Module.bsl")
    assert info.title == "ОбщийМодуль.ОбщегоНазначения.Модуль"
    assert "ОбщегоНазначения" in info.keys and "CommonModule.ОбщегоНазначения" in info.keys

    form_path = "Documents/Реализация/Forms/ФормаДокумента/Ext/Form/Module.bsl"
    form = describe_module(root, root / form_path)
    assert form.title == "Документ.Реализация.Форма.ФормаДокумента.МодульФормы"
    assert "Документ.Реализация" in form.keys

    obj = describe_module(root, root / "Catalogs/Товары/Ext/ObjectModule.bsl")
    assert obj.title == "Справочник.Товары.МодульОбъекта"

    command = describe_module(root, root / "Catalogs/Товары/Commands/Печать/Ext/CommandModule.bsl")
    assert command.title == "Справочник.Товары.Команда.Печать.МодульКоманды"

    app = describe_module(root, root / "Ext/ManagedApplicationModule.bsl")
    assert app.title == "Конфигурация.МодульУправляемогоПриложения"
