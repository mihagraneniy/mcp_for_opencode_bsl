"""Инструмент check_code: проверка BSL-кода и короткий ответ для модели."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import bsl_ls
from .bsl_ls import SEVERITY_ORDER, Diagnostic
from .config import Settings
from .help import HelpError
from .module_context import NOT_RESTORED, inside, prepare
from .platform_check import HelpLookup, PlatformReport, check_platform, global_module_exports
from .projects import (
    Project,
    ProjectError,
    load_projects,
    resolve_project,
    to_container_path,
    to_host_path,
)
from .tx_check import STANDARD, TxIssue, check_transactions

Analyzer = Callable[[Path, Settings], Awaitable[list[Diagnostic]]]

BSL_SUFFIXES = {".bsl", ".os"}
CODE_LABEL = "<код>"
MAX_MESSAGE = 200
# Сколько кодов свёрнутых замечаний перечислять в ответе
MAX_FOLDED_CODES = 8
MINOR = ("info", "hint")
# Уровень BSL LS — это тип диагностики, а не важность дефекта: «ошибкой» BSL LS считает
# и шрифт в коде. Точно ломает модуль только синтаксис, он идёт первым блоком
SYNTAX_CODES = frozenset({"parseerror", "queryparseerror"})
SYNTAX = "syntax"
_SECTIONS = {
    SYNTAX: "Синтаксис — модуль не скомпилируется",
    "error": "Уровень BSL LS «ошибка»",
    "warning": "Уровень BSL LS «предупреждение»",
    "info": "Уровень BSL LS «замечание»",
    "hint": "Уровень BSL LS «подсказка»",
}
_GROUP_ORDER = {SYNTAX: -1, **SEVERITY_ORDER}
LEVEL_NOTE = "Уровень BSL LS — тип диагностики, а не важность дефекта."
NOT_CHECKED = (
    "Не проверяется: методы и свойства переменных (нужен вывод типов) и объекты "
    "конфигурации — для них скиллы 1c-bsl-validate и 1c-query-validate."
)
# Больше модулей в папке — проверку по справке не делаем, это слишком долго
MAX_PLATFORM_FILES = 500
Source = tuple[str, str]


class CheckError(ValueError):
    """Неверные параметры проверки."""


@dataclass(frozen=True)
class CheckResult:
    text: str
    errors: int


def _short(message: str) -> str:
    return message if len(message) <= MAX_MESSAGE else message[: MAX_MESSAGE - 1] + "…"


def apply_overrides(
    diagnostics: list[Diagnostic], overrides: tuple[tuple[str, str], ...]
) -> tuple[list[Diagnostic], Counter[tuple[str, str, str]]]:
    """Меняет уровни диагностик по SEVERITY_OVERRIDES и заново сортирует их."""
    table = {code.lower(): level for code, level in overrides}
    changed: Counter[tuple[str, str, str]] = Counter()
    result: list[Diagnostic] = []
    for item in diagnostics:
        level = table.get(item.code.lower())
        if level and level != item.severity:
            changed[(item.code, item.severity, level)] += 1
            item = replace(item, severity=level)
        result.append(item)
    result.sort(key=lambda d: (SEVERITY_ORDER[d.severity], d.path, d.line, d.column))
    return result, changed


def format_result(
    diagnostics: list[Diagnostic],
    *,
    files: int,
    settings: Settings,
    display: Callable[[str], str],
    platform: PlatformReport | None = None,
    only_code: str | None = None,
    transactions: list[TxIssue] | None = None,
    tx_note: str = "",
    context_note: str = "",
) -> CheckResult:
    """Ответ модели. Ошибки и предупреждения — списком, замечания и подсказки — счётчиками
    по кодам (их список — по only_code), чтобы стилевой шум не забивал контекст."""
    diagnostics, changed = apply_overrides(diagnostics, settings.severity_overrides)
    diagnostics.sort(key=lambda d: (_GROUP_ORDER[_group(d)], d.path, d.line, d.column))
    counts = Counter(_group(d) for d in diagnostics)
    errors = counts[SYNTAX] + counts["error"]
    lines = [
        f"BSL LS {settings.bsl_ls_version}: файлов {files}. Синтаксических ошибок: "
        f"{counts[SYNTAX]}. По уровню BSL LS — ошибка: {counts['error']}, "
        f"предупреждение: {counts['warning']}, замечание: {counts['info'] + counts['hint']}."
    ]
    if context_note:
        lines.append(context_note)
    if only_code:
        wanted = only_code.strip().lower()
        listed = [d for d in diagnostics if d.code.lower() == wanted]
        minor: list[Diagnostic] = []
    else:
        listed = [d for d in diagnostics if _group(d) not in MINOR]
        minor = [d for d in diagnostics if _group(d) in MINOR]
    if only_code and not listed:
        lines.append(f"Диагностик с кодом {only_code.strip()} нет.")
    elif not listed:
        lines.append(
            "Синтаксис в порядке, ошибок и предупреждений BSL LS нет."
            if minor
            else "Проблем не найдено."
        )
    if listed:
        section = None
        for item in listed[: settings.max_diagnostics]:
            if _group(item) != section:
                section = _group(item)
                lines += ["", f"{_SECTIONS[section]}:"]
            code = f" {item.code}" if item.code else ""
            lines.append(
                f"- {display(item.path)}:{item.line}:{item.column}{code} — {_short(item.message)}"
            )
        if len(listed) > settings.max_diagnostics:
            lines += [
                "",
                f"Показано {settings.max_diagnostics} из {len(listed)}. "
                "Исправьте ошибки и проверьте снова или сузьте проверку до файла.",
            ]
        if any(_group(item) != SYNTAX for item in listed):
            lines.append(LEVEL_NOTE)
    if minor:
        lines += ["", *_folded_lines(minor)]
    if changed:
        moved = ", ".join(
            f"{code} {before}→{after} ({count})" for (code, before, after), count in changed.items()
        )
        lines.append(f"Уровень изменён настройкой SEVERITY_OVERRIDES: {moved}.")
    if platform is not None:
        lines += ["", *_platform_lines(platform, settings.max_diagnostics)]
    if transactions or tx_note:
        lines += ["", *_tx_lines(transactions or [], tx_note, settings.max_diagnostics)]
    lines += ["", NOT_CHECKED]
    return CheckResult(text="\n".join(lines), errors=errors)


def _group(item: Diagnostic) -> str:
    """Синтаксис отдельно, остальное — по уровню BSL LS."""
    return SYNTAX if item.code.lower() in SYNTAX_CODES else item.severity


def _folded_lines(minor: list[Diagnostic]) -> list[str]:
    by_code = Counter(d.code or "без кода" for d in minor)
    top = by_code.most_common(MAX_FOLDED_CODES)
    listed = ", ".join(f"{code} ×{count}" for code, count in top)
    if len(by_code) > len(top):
        listed += f" и ещё кодов: {len(by_code) - len(top)}"
    return [
        f"Свёрнуто замечаний и подсказок: {len(minor)} ({listed}).",
        f"Список по одному коду: check_code с diagnostic=\"{top[0][0]}\". "
        "Что значит код — v8std_explain_diagnostics([\"bslls:Код\"]), если подключён v8std.",
    ]


def _tx_lines(issues: list[TxIssue], note: str, limit: int) -> list[str]:
    if note:
        return [f"Проверка транзакций пропущена: {note}"]
    lines = [f"Транзакции: замечаний {len(issues)}."]
    lines += [f"- {i.label}:{i.line} {i.code} — {i.message}" for i in issues[:limit]]
    if len(issues) > limit:
        lines.append(f"Показано {limit} из {len(issues)}.")
    lines.append(STANDARD)
    return lines


def _platform_lines(report: PlatformReport, limit: int) -> list[str]:
    if report.skipped:
        return [f"Проверка по справке платформы пропущена: {report.note}"]
    issues = report.issues
    lines = [f"Платформа (по справке {report.version}): предупреждений {len(issues)}."]
    lines += [
        f"- {issue.label}:{issue.line}:{issue.column} — {issue.message}" for issue in issues[:limit]
    ]
    if len(issues) > limit:
        lines.append(f"Показано {limit} из {len(issues)}.")
    if issues:
        lines.append(
            "Проверьте имя через help_search; если это метод общего модуля, вызывайте его "
            "через имя модуля."
        )
    if report.note:
        lines.append(report.note)
    return lines


def _only(diagnostics: list[Diagnostic], prefix: str) -> list[Diagnostic]:
    """Находки внутри prefix, с путями относительно него."""
    result = []
    for item in diagnostics:
        path = inside(item.path, prefix)
        if path is not None:
            result.append(replace(item, path=path))
    return result


async def _analyze_with_context(
    target: Path, stop: Path, settings: Settings, analyzer: Analyzer, tmp: Path
) -> tuple[list[Diagnostic], str] | None:
    """BSL LS с контекстом выгрузки; None — контекст восстановить не удалось."""
    context = prepare(target, stop, tmp / "context")
    if context is None:
        return None
    diagnostics = await analyzer(context.src, settings)
    return _only(diagnostics, context.prefix), context.note


def _read(path: Path) -> str:
    return path.read_text("utf-8-sig", errors="replace")


async def _platform(
    sources: list[Source],
    lookup: HelpLookup | None,
    project: Project | None,
    *,
    total: int | None = None,
) -> PlatformReport | None:
    if lookup is None:
        return None
    if (total if total is not None else len(sources)) > MAX_PLATFORM_FILES:
        return PlatformReport(
            skipped=True,
            note=f"модулей больше {MAX_PLATFORM_FILES}, сузьте проверку до подсистемы или файла",
        )
    known = global_module_exports(Path(project.path)) if project is not None else set()
    try:
        return await check_platform(
            sources, lookup, known=known, project_used=project is not None
        )
    except HelpError as error:
        return PlatformReport(skipped=True, note=str(error))


async def _check_text(
    code: str,
    project_name: str | None,
    settings: Settings,
    analyzer: Analyzer,
    lookup: HelpLookup | None,
    only_code: str | None = None,
) -> CheckResult:
    project = _optional_project(project_name, settings) if lookup is not None else None
    with tempfile.TemporaryDirectory(prefix="check-") as tmp:
        module = Path(tmp) / "Module.bsl"
        module.write_text(code, encoding="utf-8-sig")
        diagnostics = await analyzer(Path(tmp), settings)
    platform = await _platform([(CODE_LABEL, code)], lookup, project)
    return format_result(
        diagnostics,
        files=1,
        settings=settings,
        display=lambda _: CODE_LABEL,
        platform=platform,
        only_code=only_code,
        transactions=check_transactions([(CODE_LABEL, code)]),
    )


def _optional_project(name: str | None, settings: Settings) -> Project | None:
    """Проект для текста кода: нужен только ради глобальных общих модулей."""
    try:
        projects = load_projects(settings.projects_file, settings.projects_root)
    except ProjectError:
        if name:
            raise
        return None
    return resolve_project(projects, name)


async def _check_path(
    path: str,
    project_name: str | None,
    settings: Settings,
    analyzer: Analyzer,
    lookup: HelpLookup | None,
    only_code: str | None = None,
) -> CheckResult:
    root = settings.projects_root
    projects = load_projects(settings.projects_file, root)
    project = resolve_project(projects, project_name)
    target = to_container_path(
        path, root=root, host_root=settings.host_projects_root, project=project
    )

    # Ссылки внутри выгрузки не должны уводить за пределы смонтированной папки
    real = Path(os.path.realpath(target))
    real_root = Path(os.path.realpath(root))
    if real != real_root and real_root not in real.parents:
        raise CheckError(f"Путь {path} ведёт за пределы папки с выгрузками")

    def host(container_path: str) -> str:
        return to_host_path(container_path, root=root, host_root=settings.host_projects_root)

    if real.is_file():
        if real.suffix.lower() not in BSL_SUFFIXES:
            raise CheckError(f"Это не модуль BSL: {path}. Нужен файл .bsl или папка")
        with tempfile.TemporaryDirectory(prefix="check-") as tmp:
            found = await _analyze_with_context(real, real_root, settings, analyzer, Path(tmp))
            if found is None:
                single = Path(tmp) / "file"
                single.mkdir()
                shutil.copy2(real, single / real.name)
                found = await analyzer(single, settings), NOT_RESTORED
        diagnostics, context_note = found
        shown = host(target)
        source = [(shown, _read(real))]
        platform = await _platform(source, lookup, project)
        return format_result(
            diagnostics,
            files=1,
            settings=settings,
            display=lambda _: shown,
            platform=platform,
            only_code=only_code,
            transactions=check_transactions(source),
            context_note=context_note,
        )

    if real.is_dir():
        modules = sorted(p for p in real.rglob("*") if p.suffix.lower() in BSL_SUFFIXES)
        if not modules:
            raise CheckError(f"В папке {path} нет файлов .bsl")
        with tempfile.TemporaryDirectory(prefix="check-") as tmp:
            found = await _analyze_with_context(real, real_root, settings, analyzer, Path(tmp))
            if found is None:
                found = await analyzer(real, settings), NOT_RESTORED
        diagnostics, context_note = found

        def display(rel: str) -> str:
            return host(f"{target.rstrip('/')}/{rel}")

        sources: list[Source] = []
        if len(modules) <= MAX_PLATFORM_FILES:
            sources = [(display(m.relative_to(real).as_posix()), _read(m)) for m in modules]
        platform = await _platform(
            sources if lookup is not None else [], lookup, project, total=len(modules)
        )
        too_many = len(modules) > MAX_PLATFORM_FILES
        return format_result(
            diagnostics,
            files=len(modules),
            settings=settings,
            display=display,
            platform=platform,
            only_code=only_code,
            transactions=check_transactions(sources),
            tx_note=f"модулей больше {MAX_PLATFORM_FILES}, сузьте проверку" if too_many else "",
            context_note=context_note,
        )

    raise CheckError(f"Путь не найден: {path}")


async def run_check(
    *,
    code: str | None,
    path: str | None,
    project: str | None,
    settings: Settings,
    analyzer: Analyzer | None = None,
    lookup: HelpLookup | None = None,
    only_code: str | None = None,
) -> CheckResult:
    """Проверяет код текстом (code) или файл/папку выгрузки (path).

    lookup — справка платформы для уровня 2; без неё проверяется только BSL LS.
    only_code — показать все диагностики с этим кодом, включая свёрнутые замечания.
    """
    has_code = bool(code and code.strip())
    has_path = bool(path and path.strip())
    if has_code == has_path:
        raise CheckError(
            "Передайте ровно один параметр: code (текст BSL) или path (файл или папка)"
        )
    analyzer = analyzer or bsl_ls.analyze
    if has_code:
        return await _check_text(code or "", project, settings, analyzer, lookup, only_code)
    return await _check_path(path or "", project, settings, analyzer, lookup, only_code)
