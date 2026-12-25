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
from .module_context import NOT_RESTORED, PARTIAL_ONLY, inside, prepare
from .platform_check import HelpLookup, PlatformReport, check_platform, global_module_exports
from .projects import (
    Project,
    ProjectError,
    load_projects,
    resolve_project,
    to_container_path,
    to_host_path,
)
from .synthetic import KINDS, UNKNOWN, kind_of, prepare_code
from .tx_check import STANDARD, TxIssue, check_module, check_transactions

Analyzer = Callable[[Path, Settings], Awaitable[list[Diagnostic]]]

BSL_SUFFIXES = {".bsl", ".os"}
CODE_LABEL = "<код>"
MAX_MESSAGE = 200
# Сколько разных сообщений одного кода перечислять при запросе diagnostic; места
# остальных идут одной строкой, так что в ответ помещаются все
MAX_CODE_MESSAGES = 60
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
TX_SCOPE = (
    "Проверена форма транзакции внутри каждого метода; транзакция вызывающего кода не "
    "учитывается."
)
TX_PREFIX = "tx."
# Больше модулей в папке — проверку по справке не делаем, это слишком долго
MAX_PLATFORM_FILES = 500
Source = tuple[str, str]

# Чем проверялся контекст модуля — для строки «Чем проверено»
CONTEXT_FULL = "вся выгрузка"
CONTEXT_OBJECT = "выгрузка, только этот объект"
CONTEXT_NONE = "нет, тип модуля неизвестен"


class CheckError(ValueError):
    """Неверные параметры проверки."""


@dataclass(frozen=True)
class CheckResult:
    text: str
    errors: int


@dataclass(frozen=True)
class Analysis:
    diagnostics: list[Diagnostic]
    note: str  # строка «Контекст…» для ответа
    used: str  # контекст для строки «Чем проверено»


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


def checked_line(
    settings: Settings,
    context_used: str,
    platform: PlatformReport | None,
    transactions: list[TxIssue] | None,
    tx_note: str,
) -> str:
    """Одна строка: чем проверен код — чтобы агент мог честно написать это в отчёте."""
    config = settings.bsl_ls_config
    used_file = config is not None and config.is_file()
    options = f"настройки {config.name}" if used_file and config else "настройки по умолчанию"
    if platform is None:
        help_text = "не подключена"
    elif platform.skipped:
        help_text = f"пропущена ({platform.note})"
    else:
        help_text = f"{platform.version}, выполнена"
    if tx_note:
        tx_text = "пропущена"
    elif transactions is None:
        tx_text = "не выполнялась"
    else:
        tx_text = "выполнена"
    return (
        f"Чем проверено: BSL LS {settings.bsl_ls_version} ({options}); контекст конфигурации — "
        f"{context_used}; справка платформы — {help_text}; проверка транзакций — {tx_text}."
    )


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
    context_used: str = CONTEXT_NONE,
) -> CheckResult:
    """Ответ модели. Ошибки и предупреждения — списком, замечания и подсказки — счётчиками
    по кодам. only_code — все места одного кода (BSL LS или tx.*), без других разделов."""
    diagnostics, changed = apply_overrides(diagnostics, settings.severity_overrides)
    diagnostics.sort(key=lambda d: (_GROUP_ORDER[_group(d)], d.path, d.line, d.column))
    counts = Counter(_group(d) for d in diagnostics)
    errors = counts[SYNTAX] + counts["error"]
    lines = [
        f"BSL LS {settings.bsl_ls_version}: файлов {files}. Синтаксических ошибок: "
        f"{counts[SYNTAX]}. По уровню BSL LS — ошибка: {counts['error']}, "
        f"предупреждение: {counts['warning']}, замечание: {counts['info'] + counts['hint']}.",
        checked_line(settings, context_used, platform, transactions, tx_note),
    ]
    if context_note:
        lines.append(context_note)

    wanted = (only_code or "").strip()
    if wanted.lower().startswith(TX_PREFIX):
        lines += _tx_code_lines(transactions or [], tx_note, wanted)
        return CheckResult(text="\n".join(lines), errors=errors)
    if wanted:
        listed = [d for d in diagnostics if d.code.lower() == wanted.lower()]
        if listed:
            lines += ["", *_code_lines(listed, display)]
        else:
            lines.append(
                f"Диагностик с кодом {wanted} нет. Коды проверки транзакций начинаются с tx."
            )
        return CheckResult(text="\n".join(lines), errors=errors)

    listed = [d for d in diagnostics if _group(d) not in MINOR]
    minor = [d for d in diagnostics if _group(d) in MINOR]
    if not listed:
        lines.append(
            "Синтаксис в порядке, ошибок и предупреждений BSL LS нет."
            if minor
            else "Проблем не найдено."
        )
    else:
        limit = settings.max_diagnostics
        section = None
        for item in listed[:limit]:
            if _group(item) != section:
                section = _group(item)
                lines += ["", f"{_SECTIONS[section]}:"]
            code = f" {item.code}" if item.code else ""
            lines.append(
                f"- {display(item.path)}:{item.line}:{item.column}{code} — {_short(item.message)}"
            )
        if len(listed) > limit:
            hidden = Counter(d.code or "без кода" for d in listed[limit:])
            top = hidden.most_common(1)[0][0]
            lines += [
                "",
                f"Показано {limit} из {len(listed)}. Не показаны: {_counts(hidden)}.",
                f"Все места одного кода — check_code с diagnostic=\"{top}\".",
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


def _counts(counter: Counter[str]) -> str:
    return ", ".join(f"{code} ×{count}" for code, count in counter.most_common())


def _places(by_path: dict[str, list[int]]) -> str:
    return "; ".join(
        f"{path} стр. {', '.join(str(n) for n in sorted(set(numbers)))}"
        for path, numbers in by_path.items()
    )


def _code_lines(items: list[Diagnostic], display: Callable[[str], str]) -> list[str]:
    """Все места одного кода: сообщение один раз, места — номерами строк."""
    first = items[0]
    lines = [f"{first.code} ({_SECTIONS[_group(first)]}): мест {len(items)}."]
    groups: dict[str, dict[str, list[int]]] = {}
    for item in items:
        groups.setdefault(item.message, {}).setdefault(display(item.path), []).append(item.line)
    messages = list(groups.items())
    for message, by_path in messages[:MAX_CODE_MESSAGES]:
        lines.append(f"- {_short(message)} — {_places(by_path)}")
    rest: dict[str, list[int]] = {}
    for _, by_path in messages[MAX_CODE_MESSAGES:]:
        for path, numbers in by_path.items():
            rest.setdefault(path, []).extend(numbers)
    if rest:
        count = sum(len(numbers) for numbers in rest.values())
        lines.append(f"- ещё {count} мест с другими сообщениями — {_places(rest)}")
    return lines


def _folded_lines(minor: list[Diagnostic]) -> list[str]:
    by_code = Counter(d.code or "без кода" for d in minor)
    top = by_code.most_common(1)[0][0]
    return [
        f"Свёрнуто замечаний и подсказок: {len(minor)} ({_counts(by_code)}).",
        f"Список по одному коду: check_code с diagnostic=\"{top}\". "
        "Что значит код — v8std_explain_diagnostics([\"bslls:Код\"]), если подключён v8std.",
    ]


def _tx_lines(issues: list[TxIssue], note: str, limit: int) -> list[str]:
    if note:
        return [f"Проверка транзакций пропущена: {note}"]
    lines = [f"Транзакции: замечаний {len(issues)}."]
    lines += [f"- {i.label}:{i.line} {i.code} — {i.message}" for i in issues[:limit]]
    if len(issues) > limit:
        hidden = Counter(issue.code for issue in issues[limit:])
        lines.append(f"Показано {limit} из {len(issues)}. Не показаны: {_counts(hidden)}.")
    lines += [TX_SCOPE, STANDARD]
    return lines


def _tx_code_lines(issues: list[TxIssue], note: str, wanted: str) -> list[str]:
    """Замечания о транзакциях с одним кодом; «tx.*» — все."""
    if note:
        return [f"Проверка транзакций пропущена: {note}"]
    key = wanted.lower()
    picked = issues if key in ("tx.*", "tx.") else [i for i in issues if i.code.lower() == key]
    if not picked:
        return [f"Замечаний о транзакциях с кодом {wanted} нет."]
    lines = ["", f"Транзакции, {wanted}: замечаний {len(picked)}."]
    lines += [f"- {i.label}:{i.line} {i.code} — {i.message}" for i in picked]
    lines += [TX_SCOPE, STANDARD]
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


def _drop_partial(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    """Убирает диагностики, которые верны только на полном составе конфигурации."""
    return [d for d in diagnostics if d.code.lower() not in PARTIAL_ONLY]


async def _analyze_with_context(
    target: Path, stop: Path, settings: Settings, analyzer: Analyzer, tmp: Path
) -> Analysis | None:
    """BSL LS с контекстом выгрузки; None — контекст восстановить не удалось."""
    context = prepare(target, stop, tmp / "context")
    if context is None:
        return None
    diagnostics = _only(await analyzer(context.src, settings), context.prefix)
    if context.partial:
        return Analysis(_drop_partial(diagnostics), context.note, CONTEXT_OBJECT)
    return Analysis(diagnostics, context.note, CONTEXT_FULL)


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
    module: str | None = None,
) -> CheckResult:
    kind = None
    if module and module.strip():
        kind = kind_of(module)
        if kind is None:
            raise CheckError(
                f"Неизвестный вид модуля «{module}»: объект, менеджер, форма, общий или команда"
            )
    project = _optional_project(project_name, settings) if lookup is not None else None
    with tempfile.TemporaryDirectory(prefix="check-") as tmp:
        if kind is not None:
            context = prepare_code(code, kind, Path(tmp))
            found = _only(await analyzer(context.src, settings), context.prefix)
            analysis = Analysis(
                _drop_partial(found), context.note, f"синтетическая, {KINDS[kind][0]}"
            )
        else:
            module_file = Path(tmp) / "Module.bsl"
            module_file.write_text(code, encoding="utf-8-sig")
            analysis = Analysis(await analyzer(Path(tmp), settings), UNKNOWN, CONTEXT_NONE)
    platform = await _platform([(CODE_LABEL, code)], lookup, project)
    return format_result(
        analysis.diagnostics,
        files=1,
        settings=settings,
        display=lambda _: CODE_LABEL,
        platform=platform,
        only_code=only_code,
        transactions=check_module(CODE_LABEL, code, object_module=kind == "объект"),
        context_note=analysis.note,
        context_used=analysis.used,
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
            analysis = await _analyze_with_context(real, real_root, settings, analyzer, Path(tmp))
            if analysis is None:
                single = Path(tmp) / "file"
                single.mkdir()
                shutil.copy2(real, single / real.name)
                found = await analyzer(single, settings)
                analysis = Analysis(found, NOT_RESTORED, CONTEXT_NONE)
        shown = host(target)
        source = [(shown, _read(real))]
        platform = await _platform(source, lookup, project)
        return format_result(
            analysis.diagnostics,
            files=1,
            settings=settings,
            display=lambda _: shown,
            platform=platform,
            only_code=only_code,
            transactions=check_transactions(source),
            context_note=analysis.note,
            context_used=analysis.used,
        )

    if real.is_dir():
        modules = sorted(p for p in real.rglob("*") if p.suffix.lower() in BSL_SUFFIXES)
        if not modules:
            raise CheckError(f"В папке {path} нет файлов .bsl")
        with tempfile.TemporaryDirectory(prefix="check-") as tmp:
            analysis = await _analyze_with_context(real, real_root, settings, analyzer, Path(tmp))
            if analysis is None:
                analysis = Analysis(await analyzer(real, settings), NOT_RESTORED, CONTEXT_NONE)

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
            analysis.diagnostics,
            files=len(modules),
            settings=settings,
            display=display,
            platform=platform,
            only_code=only_code,
            transactions=check_transactions(sources),
            tx_note=f"модулей больше {MAX_PLATFORM_FILES}, сузьте проверку" if too_many else "",
            context_note=analysis.note,
            context_used=analysis.used,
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
    module: str | None = None,
) -> CheckResult:
    """Проверяет код текстом (code) или файл/папку выгрузки (path).

    lookup — справка платформы для уровня 2; без неё проверяется только BSL LS.
    only_code — все места одного кода (BSL LS или tx.*), включая свёрнутые замечания.
    module — вид модуля для кода текстом: объект, менеджер, форма, общий, команда.
    """
    has_code = bool(code and code.strip())
    has_path = bool(path and path.strip())
    if has_code == has_path:
        raise CheckError(
            "Передайте ровно один параметр: code (текст BSL) или path (файл или папка)"
        )
    if has_path and module and module.strip():
        raise CheckError(
            "module указывается только вместе с code: у файла выгрузки вид модуля известен "
            "по его пути"
        )
    analyzer = analyzer or bsl_ls.analyze
    if has_code:
        return await _check_text(
            code or "", project, settings, analyzer, lookup, only_code, module
        )
    return await _check_path(path or "", project, settings, analyzer, lookup, only_code)
