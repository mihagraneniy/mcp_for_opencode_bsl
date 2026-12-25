"""Проверки с настоящим BSL LS. Нужны Java 21 и BSL_LS_JAR; в CI запускаются отдельной задачей."""

from __future__ import annotations

import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from dump_fixture import ASSIGN, write_dump

from onec_mcp.check import run_check
from onec_mcp.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.skipif(
        not os.environ.get("BSL_LS_JAR") or not shutil.which("java"),
        reason="нужны java и BSL_LS_JAR",
    ),
]


@pytest.fixture
def real_settings(settings: Settings) -> Settings:
    env = Settings.from_env()
    return replace(settings, bsl_ls_jar=env.bsl_ls_jar, java_opts=env.java_opts)


def _code(name: str) -> str:
    return (FIXTURES / "bsl" / name).read_text(encoding="utf-8")


async def test_broken_code_has_errors(real_settings: Settings) -> None:
    result = await run_check(code=_code("broken.bsl"), path=None, project=None,
                             settings=real_settings)
    print(result.text)
    assert result.errors >= 1
    assert "<код>:" in result.text


async def test_valid_code_has_no_errors(real_settings: Settings) -> None:
    result = await run_check(code=_code("valid.bsl"), path=None, project=None,
                             settings=real_settings)
    print(result.text)
    assert result.errors == 0


async def test_directory_of_dump(real_settings: Settings) -> None:
    module = Path(real_settings.projects_root) / "erp" / "cf" / "CommonModules" / "Т" / "Ext"
    module.mkdir(parents=True)
    (module / "Module.bsl").write_text(_code("broken.bsl"), encoding="utf-8-sig")
    result = await run_check(code=None, path="CommonModules", project="erp",
                             settings=real_settings)
    print(result.text)
    assert result.errors >= 1
    assert "C:/1c/dumps/erp/cf/CommonModules/Т/Ext/Module.bsl:" in result.text


async def test_object_module_knows_its_type(real_settings: Settings) -> None:
    # Присваивание реквизиту в модуле объекта — не неиспользуемая переменная (M-1)
    write_dump(Path(real_settings.projects_root) / "erp" / "cf")
    result = await run_check(
        code=None, path="Documents/Заказ/Ext/ObjectModule.bsl", project="erp",
        settings=real_settings, only_code="UnusedLocalVariable",
    )
    print(result.text)
    assert "Контекст: проверено вместе с Configuration.xml" in result.text
    assert "Диагностик с кодом UnusedLocalVariable нет." in result.text


async def test_common_module_keeps_unused_variable(real_settings: Settings) -> None:
    write_dump(Path(real_settings.projects_root) / "erp" / "cf")
    result = await run_check(
        code=None, path="CommonModules/Общий/Ext/Module.bsl", project="erp",
        settings=real_settings, only_code="UnusedLocalVariable",
    )
    print(result.text)
    assert "Module.bsl стр. 2" in result.text


QUERY = (
    "Процедура Заполнить() Экспорт\n"
    "\tЗапрос = Новый Запрос(\"ВЫБРАТЬ Т.Ссылка ИЗ Справочник.Номенклатура КАК Т\");\n"
    "\tЗапрос.Выполнить();\n"
    "КонецПроцедуры\n"
)


async def test_partial_context_has_no_missing_table(real_settings: Settings) -> None:
    # M-13: в составе только документ — таблица справочника «не существует», это ложь
    root = write_dump(Path(real_settings.projects_root) / "erp" / "cf")
    (root / "Documents/Заказ/Ext/ObjectModule.bsl").write_text(QUERY, encoding="utf-8-sig")
    result = await run_check(
        code=None, path="Documents/Заказ/Ext/ObjectModule.bsl", project="erp",
        settings=real_settings, only_code="QueryToMissingMetadata",
    )
    print(result.text)
    assert "Диагностик с кодом QueryToMissingMetadata нет." in result.text


async def test_code_text_with_module_kind(real_settings: Settings) -> None:
    # M-2: модуль объекта и формы не проверяются на UnusedLocalVariable, общий — да
    for kind in ("объект", "форма"):
        result = await run_check(
            code=ASSIGN, path=None, project=None, settings=real_settings, module=kind,
            only_code="UnusedLocalVariable",
        )
        print(result.text)
        assert "Диагностик с кодом UnusedLocalVariable нет." in result.text, kind
    for kind in ("общий", None):
        result = await run_check(
            code=ASSIGN, path=None, project=None, settings=real_settings, module=kind,
            only_code="UnusedLocalVariable",
        )
        print(result.text)
        assert "<код> стр. 2" in result.text, kind
