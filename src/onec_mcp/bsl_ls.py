"""Запуск BSL Language Server в режиме анализа и разбор его JSON-отчёта."""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .config import Settings

REPORT_FILE = "bsl-json.json"

# В отчёте важность — имя уровня LSP ("Error"), на всякий случай понимаем и номер (1..4)
_SEVERITY_BY_NAME = {
    "error": "error",
    "warning": "warning",
    "information": "info",
    "info": "info",
    "hint": "hint",
}
_SEVERITY_BY_NUMBER = {1: "error", 2: "warning", 3: "info", 4: "hint"}
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2, "hint": 3}


class BslLsError(RuntimeError):
    """BSL LS не запустился или не выдал отчёт."""


@dataclass(frozen=True)
class Diagnostic:
    path: str  # относительно проверяемой папки, через "/"
    line: int  # с 1
    column: int  # с 1
    severity: str  # error | warning | info | hint
    code: str
    message: str


def _severity(value: Any) -> str:
    if isinstance(value, bool):
        return "warning"
    if isinstance(value, int):
        return _SEVERITY_BY_NUMBER.get(value, "warning")
    if isinstance(value, str):
        return _SEVERITY_BY_NAME.get(value.strip().lower(), "warning")
    return "warning"


def _code(value: Any) -> str:
    if isinstance(value, dict):  # Either<String, Number> без своего сериализатора
        value = value.get("left") if value.get("left") is not None else value.get("right")
    return "" if value is None else str(value)


def _message(value: Any) -> str:
    if isinstance(value, dict):  # MarkupContent или Either без своего сериализатора
        value = value.get("value") or value.get("left") or value.get("right") or ""
        if isinstance(value, dict):
            value = value.get("value", "")
    return " ".join(str(value or "").split())


def _relative_path(raw: Any, source_dir: Path) -> str:
    text = str(raw or "")
    if text.startswith("file:"):
        text = unquote(urlparse(text).path)
        if re.match(r"^/[A-Za-z]:/", text):
            text = text[1:]
    path = Path(text)
    if not path.is_absolute():
        return path.as_posix()
    try:
        return path.resolve().relative_to(source_dir.resolve()).as_posix()
    except (ValueError, OSError):
        return path.name


def _position(diagnostic: dict[str, Any]) -> tuple[int, int]:
    start = (diagnostic.get("range") or {}).get("start") or {}
    try:
        return int(start.get("line", 0)) + 1, int(start.get("character", 0)) + 1
    except (TypeError, ValueError):
        return 1, 1


def parse_report(data: dict[str, Any], source_dir: Path) -> list[Diagnostic]:
    """Диагностики из отчёта, сначала ошибки, затем по файлу и строке."""
    result: list[Diagnostic] = []
    for info in data.get("fileinfos") or []:
        path = _relative_path(info.get("path"), source_dir)
        for item in info.get("diagnostics") or []:
            line, column = _position(item)
            result.append(
                Diagnostic(
                    path=path,
                    line=line,
                    column=column,
                    severity=_severity(item.get("severity")),
                    code=_code(item.get("code")),
                    message=_message(item.get("message")),
                )
            )
    result.sort(key=lambda d: (SEVERITY_ORDER[d.severity], d.path, d.line, d.column))
    return result


def build_command(src_dir: Path, output_dir: Path, settings: Settings) -> list[str]:
    command = [
        settings.java_bin,
        *shlex.split(settings.java_opts),
        "-jar",
        str(settings.bsl_ls_jar),
        "--analyze",
        "--srcDir",
        str(src_dir),
        "--reporter",
        "json",
        "--outputDir",
        str(output_dir),
        "--silent",
    ]
    if settings.bsl_ls_config and settings.bsl_ls_config.is_file():
        command += ["--configuration", str(settings.bsl_ls_config)]
    return command


async def analyze(src_dir: Path, settings: Settings) -> list[Diagnostic]:
    """Прогоняет BSL LS по папке и возвращает диагностики."""
    if not settings.bsl_ls_jar.is_file():
        raise BslLsError(f"Не найден BSL LS: {settings.bsl_ls_jar}")

    with tempfile.TemporaryDirectory(prefix="bslls-out-") as output:
        output_dir = Path(output)
        process = await asyncio.create_subprocess_exec(
            *build_command(src_dir, output_dir, settings),
            cwd=str(src_dir),  # относительные пути в отчёте считаются от рабочей папки
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=settings.check_timeout
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise BslLsError(
                f"BSL LS не уложился в {settings.check_timeout} с. Сузьте проверку до файла"
            ) from None

        report = output_dir / REPORT_FILE
        if not report.is_file():
            tail = (stderr or stdout or b"").decode("utf-8", "replace").strip()[-800:]
            raise BslLsError(f"BSL LS завершился с кодом {process.returncode} без отчёта. {tail}")
        data = json.loads(report.read_text(encoding="utf-8"))

    return parse_report(data, src_dir)
