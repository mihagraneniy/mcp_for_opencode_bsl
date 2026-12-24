from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from onec_mcp.bsl_ls import Diagnostic
from onec_mcp.check import CODE_LABEL, CheckError, run_check
from onec_mcp.config import Settings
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
    assert "Ошибок: 1, предупреждений: 1" in result.text
    assert f"- {CODE_LABEL}:3:1 ParseError — текст" in result.text
    assert result.text.index("Ошибки:") < result.text.index("Предупреждения:")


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
