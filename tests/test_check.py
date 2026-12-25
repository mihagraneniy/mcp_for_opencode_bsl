from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from dump_fixture import write_dump

from onec_mcp.bsl_ls import Diagnostic
from onec_mcp.check import CODE_LABEL, CheckError, run_check
from onec_mcp.config import Settings, parse_overrides
from onec_mcp.module_context import NOT_RESTORED, RESTORED
from onec_mcp.projects import ProjectError

pytestmark = pytest.mark.anyio


class FakeAnalyzer:
    """Подменяет BSL LS: запоминает, что ему дали, и возвращает заданные диагностики."""

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        self.diagnostics = diagnostics
        self.seen: list[str] = []

    async def __call__(self, src_dir: Path, settings: Settings) -> list[Diagnostic]:
        self.seen = sorted(p.relative_to(src_dir).as_posix() for p in src_dir.rglob("*.bsl"))
        return self.diagnostics


def _d(severity: str, line: int = 1, path: str = "Module.bsl", code: str = "X") -> Diagnostic:
    return Diagnostic(path=path, line=line, column=1, severity=severity, code=code, message="текст")


async def test_check_text(settings: Settings) -> None:
    fake = FakeAnalyzer([_d("error", 3, code="ParseError"), _d("warning", 5)])
    result = await run_check(
        code="Процедура Т(\nКонецПроцедуры", path=None, project=None, settings=settings,
        analyzer=fake,
    )
    assert fake.seen == ["Module.bsl"]
    assert result.errors == 1
    header = "Синтаксических ошибок: 1. По уровню BSL LS — ошибка: 0, предупреждение: 1"
    assert header in result.text
    assert f"- {CODE_LABEL}:3:1 ParseError — текст" in result.text
    assert result.text.index("Синтаксис — модуль не скомпилируется:") < result.text.index(
        "Уровень BSL LS «предупреждение»:"
    )
    assert "Ошибки:" not in result.text
    assert "тип диагностики, а не важность" in result.text


async def test_clean_code(settings: Settings) -> None:
    result = await run_check(
        code="Процедура Т()\nКонецПроцедуры", path=None, project=None, settings=settings,
        analyzer=FakeAnalyzer([]),
    )
    assert result.errors == 0
    assert "Проблем не найдено." in result.text


async def test_output_is_limited(settings: Settings) -> None:
    limited = replace(settings, max_diagnostics=2)
    result = await run_check(
        code="x", path=None, project=None, settings=limited,
        analyzer=FakeAnalyzer([_d("warning", n) for n in range(1, 6)]),
    )
    assert result.text.count(f"- {CODE_LABEL}:") == 2
    assert "Показано 2 из 5" in result.text


async def test_minor_diagnostics_are_folded(settings: Settings) -> None:
    fake = FakeAnalyzer(
        [_d("warning", 2), _d("info", 3, code="Typo"), _d("info", 4, code="Typo"), _d("hint", 5)]
    )
    result = await run_check(code="x", path=None, project=None, settings=settings, analyzer=fake)
    assert "замечание: 3." in result.text
    assert result.text.count(f"- {CODE_LABEL}:") == 1
    assert "«замечание»:" not in result.text and "«подсказка»:" not in result.text
    assert "Свёрнуто замечаний и подсказок: 3 (Typo ×2, X ×1)." in result.text
    assert 'diagnostic="Typo"' in result.text


async def test_only_minor_diagnostics(settings: Settings) -> None:
    fake = FakeAnalyzer([_d("info", 3, code="Typo")])
    result = await run_check(code="x", path=None, project=None, settings=settings, analyzer=fake)
    assert "ошибок и предупреждений BSL LS нет." in result.text
    assert "Проблем не найдено." not in result.text


async def test_filter_by_code_shows_folded(settings: Settings) -> None:
    fake = FakeAnalyzer([_d("warning", 2), _d("info", 3, code="Typo"), _d("info", 7, code="Typo")])
    result = await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=fake, only_code="typo"
    )
    # Сообщение один раз, места — номерами строк (M-5)
    assert "Typo (Уровень BSL LS «замечание»): мест 2." in result.text
    assert f"- текст — {CODE_LABEL} стр. 3, 7" in result.text
    assert f"{CODE_LABEL}:2:1 X" not in result.text
    assert "Свёрнуто" not in result.text

    result = await run_check(
        code="x", path=None, project=None, settings=settings, analyzer=fake, only_code="Нет"
    )
    assert "Диагностик с кодом Нет нет." in result.text


async def test_severity_overrides(settings: Settings) -> None:
    # По умолчанию UnknownMember понижается до info и уходит в свёрнутые
    fake = FakeAnalyzer([_d("warning", 2, code="UnknownMember"), _d("info", 3, code="Typo")])
    result = await run_check(code="x", path=None, project=None, settings=settings, analyzer=fake)
    assert "предупреждение: 0" in result.text
    assert "UnknownMember ×1" in result.text
    assert "SEVERITY_OVERRIDES: UnknownMember warning→info (1)" in result.text

    # Повышение до error меняет и порядок, и код возврата
    strict = replace(settings, severity_overrides=(("Typo", "error"),))
    result = await run_check(code="x", path=None, project=None, settings=strict, analyzer=fake)
    assert result.errors == 1
    assert result.text.index("«ошибка»:") < result.text.index("«предупреждение»:")


async def test_style_elements_are_not_errors_by_default(settings: Settings) -> None:
    # Шрифт в коде BSL LS считает ошибкой; по умолчанию это замечание (M-3)
    fake = FakeAnalyzer([_d("error", 4, code="StyleElementConstructors")])
    result = await run_check(code="x", path=None, project=None, settings=settings, analyzer=fake)
    assert result.errors == 0
    assert "«ошибка»:" not in result.text and "Ошибки" not in result.text
    assert "StyleElementConstructors ×1" in result.text


async def test_transactions_section(settings: Settings) -> None:
    code = "Процедура А()\n\tНачатьТранзакцию();\n\tЗафиксироватьТранзакцию();\nКонецПроцедуры\n"
    result = await run_check(
        code=code, path=None, project=None, settings=settings, analyzer=FakeAnalyzer([])
    )
    assert "Транзакции: замечаний 1." in result.text
    assert f"- {CODE_LABEL}:2 tx.no-try — " in result.text
    assert "Эталон: НачатьТранзакцию" in result.text
    assert "транзакция вызывающего кода не учитывается" in result.text
    # Ошибкой это не считается: код возврата зависит только от BSL LS
    assert result.errors == 0

    clean = await run_check(
        code="Процедура Т()\nКонецПроцедуры", path=None, project=None, settings=settings,
        analyzer=FakeAnalyzer([]),
    )
    assert "Транзакции" not in clean.text


def test_parse_overrides() -> None:
    assert parse_overrides("UnknownMember=info; Typo = HINT;") == (
        ("UnknownMember", "info"),
        ("Typo", "hint"),
    )
    assert parse_overrides("-") == () == parse_overrides(" ")
    with pytest.raises(ValueError, match="SEVERITY_OVERRIDES"):
        parse_overrides("Typo=critical")


@pytest.mark.parametrize(("code", "path"), [(None, None), ("  ", None), ("x", "y")])
async def test_exactly_one_source(settings: Settings, code, path) -> None:
    with pytest.raises(CheckError):
        await run_check(code=code, path=path, project=None, settings=settings,
                        analyzer=FakeAnalyzer([]))


def _module(settings: Settings, relative: str) -> Path:
    file = Path(settings.projects_root) / "erp" / "cf" / relative
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("Процедура А()\nКонецПроцедуры\n", encoding="utf-8-sig")
    return file


async def test_check_file_by_host_path(settings: Settings) -> None:
    _module(settings, "CommonModules/Общий/Ext/Module.bsl")
    fake = FakeAnalyzer([_d("error", 2)])
    result = await run_check(
        code=None, path="C:\\1c\\dumps\\erp\\cf\\CommonModules\\Общий\\Ext\\Module.bsl",
        project=None, settings=settings, analyzer=fake,
    )
    assert fake.seen == ["Module.bsl"]  # проверяется копия файла, а не вся выгрузка
    assert "- C:/1c/dumps/erp/cf/CommonModules/Общий/Ext/Module.bsl:2:1 X" in result.text


async def test_check_file_with_dump_context(settings: Settings) -> None:
    write_dump(Path(settings.projects_root) / "erp" / "cf")
    fake = FakeAnalyzer(
        [
            _d("warning", 2, path="Documents/Заказ/Ext/ObjectModule.bsl"),
            _d("warning", 5, path="Documents/Заказ/Ext/ManagerModule.bsl"),
        ]
    )
    result = await run_check(
        code=None, path="C:/1c/dumps/erp/cf/Documents/Заказ/Ext/ObjectModule.bsl",
        project=None, settings=settings, analyzer=fake,
    )
    # BSL LS получает объект целиком, но в ответе только проверяемый файл
    assert fake.seen == [
        "Documents/Заказ/Ext/ManagerModule.bsl",
        "Documents/Заказ/Ext/ObjectModule.bsl",
    ]
    assert "- C:/1c/dumps/erp/cf/Documents/Заказ/Ext/ObjectModule.bsl:2:1 X" in result.text
    assert ":5:1" not in result.text
    assert RESTORED in result.text


async def test_check_without_context_says_so(settings: Settings) -> None:
    _module(settings, "CommonModules/Общий/Ext/Module.bsl")
    result = await run_check(
        code=None, path="CommonModules/Общий/Ext/Module.bsl", project="erp",
        settings=settings, analyzer=FakeAnalyzer([]),
    )
    assert NOT_RESTORED in result.text


async def test_check_dir_relative_to_project(settings: Settings) -> None:
    _module(settings, "CommonModules/А/Ext/Module.bsl")
    _module(settings, "CommonModules/Б/Ext/Module.bsl")
    fake = FakeAnalyzer([_d("warning", 1, path="Б/Ext/Module.bsl")])
    result = await run_check(
        code=None, path="CommonModules", project="erp", settings=settings, analyzer=fake,
    )
    assert fake.seen == ["А/Ext/Module.bsl", "Б/Ext/Module.bsl"]
    assert "файлов 2" in result.text
    assert "- C:/1c/dumps/erp/cf/CommonModules/Б/Ext/Module.bsl:1:1 X" in result.text


async def test_path_errors(settings: Settings) -> None:
    (Path(settings.projects_root) / "erp" / "cf" / "Configuration.xml").write_text("<x/>")
    fake = FakeAnalyzer([])
    with pytest.raises(CheckError, match="не модуль"):
        await run_check(code=None, path="Configuration.xml", project="erp",
                        settings=settings, analyzer=fake)
    with pytest.raises(CheckError, match="не найден"):
        await run_check(code=None, path="Нет/Такого.bsl", project="erp",
                        settings=settings, analyzer=fake)
    with pytest.raises(CheckError, match="нет файлов"):
        await run_check(code=None, path=".", project="erp", settings=settings, analyzer=fake)
    with pytest.raises(ProjectError):
        await run_check(code=None, path="D:/чужое/Module.bsl", project=None,
                        settings=settings, analyzer=fake)


async def test_symlink_outside_root_is_rejected(settings: Settings, tmp_path: Path) -> None:
    outside = tmp_path / "outside.bsl"
    outside.write_text("x", encoding="utf-8")
    link = Path(settings.projects_root) / "erp" / "cf" / "link.bsl"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("символические ссылки недоступны")
    with pytest.raises(CheckError, match="за пределы"):
        await run_check(code=None, path="link.bsl", project="erp", settings=settings,
                        analyzer=FakeAnalyzer([]))
