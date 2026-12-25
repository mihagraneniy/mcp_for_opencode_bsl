"""Ответ check_code: все находки доступны, коды tx.*, строка «Чем проверено», вид модуля
для кода текстом и неполный состав конфигурации (M-2, M-5, M-7, M-10, M-11, M-13)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from dump_fixture import write_dump
from test_check import FakeAnalyzer, _d

from onec_mcp.check import CODE_LABEL, CheckError, run_check
from onec_mcp.config import Settings
from onec_mcp.synthetic import UNKNOWN

pytestmark = pytest.mark.anyio

TX_CODE = "Процедура А()\n\tНачатьТранзакцию();\n\tЗафиксироватьТранзакцию();\nКонецПроцедуры\n"


async def test_all_findings_reachable(settings: Settings) -> None:
    # M-5: непоказанное — счётчиками по кодам, свёрнутые коды — все, без «и ещё кодов»
    limited = replace(settings, max_diagnostics=2)
    listed = [_d("warning", n, code="А") for n in (1, 2, 3)] + [
        _d("warning", n, code="Б") for n in (4, 5)
    ]
    folded = [_d("info", 10 + n, code=f"Код{n}") for n in range(10)]
    result = await run_check(
        code="x", path=None, project=None, settings=limited,
        analyzer=FakeAnalyzer(listed + folded),
    )
    assert "Показано 2 из 5. Не показаны: Б ×2, А ×1." in result.text
    assert 'Все места одного кода — check_code с diagnostic="Б".' in result.text
    assert all(f"Код{n} ×1" in result.text for n in range(10))
    assert "и ещё кодов" not in result.text


async def test_one_code_lists_every_place(settings: Settings) -> None:
    fake = FakeAnalyzer([_d("warning", n, code="UnusedLocalVariable") for n in range(1, 31)])
    result = await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=fake,
        only_code="UnusedLocalVariable",
    )
    assert "мест 30." in result.text
    places = ", ".join(str(n) for n in range(1, 31))
    assert f"- текст — {CODE_LABEL} стр. {places}" in result.text


async def test_tx_code_is_searched_among_transactions(settings: Settings) -> None:
    # M-10: tx.* ищется среди замечаний о транзакциях, другие разделы не выводятся
    fake = FakeAnalyzer([_d("warning", 3)])
    result = await run_check(
        code=TX_CODE, path=None, project=None, settings=settings, analyzer=fake,
        only_code="tx.no-try",
    )
    assert "Транзакции, tx.no-try: замечаний 1." in result.text
    assert f"- {CODE_LABEL}:2 tx.no-try — " in result.text
    assert "Диагностик с кодом" not in result.text
    assert f"{CODE_LABEL}:3:1 X" not in result.text
    result = await run_check(
        code=TX_CODE, path=None, project=None, settings=settings, analyzer=fake,
        only_code="tx.no-commit",
    )
    assert "Замечаний о транзакциях с кодом tx.no-commit нет." in result.text


async def test_bsl_code_hides_other_sections(settings: Settings) -> None:
    # M-10: код BSL LS в модуле с замечаниями о транзакциях — без раздела «Транзакции»
    fake = FakeAnalyzer([_d("warning", 3)])
    result = await run_check(
        code=TX_CODE, path=None, project=None, settings=settings, analyzer=fake,
        only_code="X",
    )
    assert "X (Уровень BSL LS «предупреждение»): мест 1." in result.text
    assert "Транзакции" not in result.text and "Эталон" not in result.text
    assert "Не проверяется" not in result.text


async def test_checked_line(settings: Settings) -> None:
    # M-7: одной строкой — чем проверено
    result = await run_check(
        code=TX_CODE, path=None, project=None, settings=settings, analyzer=FakeAnalyzer([])
    )
    assert (
        "Чем проверено: BSL LS test (настройки по умолчанию); контекст конфигурации — нет, "
        "тип модуля неизвестен; справка платформы — не подключена; проверка транзакций — "
        "выполнена."
    ) in result.text


async def test_rollback_note_mentions_common_module(settings: Settings) -> None:
    # M-11: запись в журнал через свой общий модуль не распознаётся — сказано в замечании
    code = (
        "Процедура А()\n\tНачатьТранзакцию();\n\tПопытка\n\t\tЗафиксироватьТранзакцию();\n"
        "\tИсключение\n\t\tОтменитьТранзакцию();\n\t\tЖурнал.Записать();\n"
        "\t\tВызватьИсключение;\n\tКонецПопытки;\nКонецПроцедуры\n"
    )
    result = await run_check(
        code=code, path=None, project=None, settings=settings, analyzer=FakeAnalyzer([]),
        only_code="tx.rollback-not-logged",
    )
    assert "tx.rollback-not-logged" in result.text
    assert "Модуль.Метод(...), не распознаётся" in result.text


async def test_code_with_module_kind(settings: Settings) -> None:
    # M-2: код текстом кладётся туда, где BSL LS ждёт модуль указанного вида
    fake = FakeAnalyzer([_d("warning", 2, path="Documents/Проверка/Ext/ObjectModule.bsl")])
    result = await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=fake, module="объект"
    )
    assert fake.seen == ["Documents/Проверка/Ext/ObjectModule.bsl"]
    assert f"- {CODE_LABEL}:2:1 X" in result.text
    assert "код проверен как модуль объекта документа" in result.text
    assert UNKNOWN not in result.text

    fake = FakeAnalyzer([])
    await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=fake, module="Форма"
    )
    assert fake.seen == ["Documents/Проверка/Forms/Форма/Ext/Form/Module.bsl"]

    result = await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=FakeAnalyzer([])
    )
    assert UNKNOWN in result.text
    with pytest.raises(CheckError, match="Неизвестный вид модуля"):
        await run_check(
            code="x", path=None, project=None, settings=settings, analyzer=fake, module="регистр"
        )
    with pytest.raises(CheckError, match="только вместе с code"):
        await run_check(
            code=None, path="CommonModules", project="erp", settings=settings, analyzer=fake,
            module="общий",
        )


async def test_partial_context_drops_query_to_missing_metadata(settings: Settings) -> None:
    # M-13: в урезанном составе любая чужая таблица запроса «не существует»
    write_dump(Path(settings.projects_root) / "erp" / "cf")
    module = "Documents/Заказ/Ext/ObjectModule.bsl"
    fake = FakeAnalyzer([_d("error", 2, path=module, code="QueryToMissingMetadata")])
    result = await run_check(
        code=None, path=f"C:/1c/dumps/erp/cf/{module}", project=None, settings=settings,
        analyzer=fake, only_code="QueryToMissingMetadata",
    )
    assert "Диагностик с кодом QueryToMissingMetadata нет." in result.text
    assert "таблицы запросов с конфигурацией не сверялись" in result.text
    assert "контекст конфигурации — выгрузка, только этот объект" in result.text
    # Вся выгрузка — состав полный, диагностика остаётся
    result = await run_check(
        code=None, path="C:/1c/dumps/erp/cf", project=None, settings=settings,
        analyzer=fake, only_code="QueryToMissingMetadata",
    )
    assert "QueryToMissingMetadata (Уровень BSL LS «ошибка»): мест 1." in result.text
    assert "контекст конфигурации — вся выгрузка" in result.text
