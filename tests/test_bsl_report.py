from __future__ import annotations

from pathlib import Path

from onec_mcp.bsl_ls import build_command, parse_report
from onec_mcp.config import Settings


def _diag(line: int, char: int, severity, code, message) -> dict:
    return {
        "range": {
            "start": {"line": line, "character": char},
            "end": {"line": line, "character": 9},
        },
        "severity": severity,
        "code": code,
        "source": "bsl-language-server",
        "message": message,
    }


def test_report_as_written_by_bsl_ls(tmp_path: Path) -> None:
    # Формат JsonReporter 1.0.7: path — URI, code и message — строки, severity — имя уровня
    module = tmp_path / "CommonModules" / "Общий" / "Ext" / "Module.bsl"
    data = {
        "date": "2026-12-22 10:00:00",
        "sourceDir": str(tmp_path),
        "fileinfos": [
            {
                "path": module.as_uri(),
                "mdoRef": "",
                "diagnostics": [
                    _diag(9, 0, "Warning", "LineLength", "Длина   строки превышает 120"),
                    _diag(2, 4, "Error", "ParseError", "Ошибка разбора"),
                    _diag(5, 0, "Hint", "MissingSpace", "Нет пробела"),
                ],
            }
        ],
    }
    result = parse_report(data, tmp_path)

    assert [d.code for d in result] == ["ParseError", "LineLength", "MissingSpace"]
    first = result[0]
    assert (first.path, first.line, first.column) == ("CommonModules/Общий/Ext/Module.bsl", 3, 5)
    assert first.severity == "error"
    assert result[1].message == "Длина строки превышает 120"
    assert result[2].severity == "hint"


def test_report_with_other_shapes(tmp_path: Path) -> None:
    data = {
        "fileinfos": [
            {
                "path": "Module.bsl",
                "diagnostics": [
                    _diag(0, 0, 1, {"left": "ParseError"}, {"kind": "plaintext", "value": "Текст"}),
                    _diag(1, 0, 3, {"right": 42}, None),
                    {"severity": "Нечто", "message": "без позиции"},
                ],
            },
            {"path": "Empty.bsl"},
        ]
    }
    result = parse_report(data, tmp_path)

    assert [(d.severity, d.code) for d in result] == [
        ("error", "ParseError"),
        ("warning", ""),
        ("info", "42"),
    ]
    assert result[0].message == "Текст"
    assert result[1].line == 1 and result[1].column == 1
    assert all(d.path == "Module.bsl" for d in result)


def test_empty_report(tmp_path: Path) -> None:
    assert parse_report({}, tmp_path) == []
    assert parse_report({"fileinfos": None}, tmp_path) == []


def test_command_uses_configuration_only_if_present(tmp_path: Path) -> None:
    settings = Settings(java_opts="-Xmx512m -Dfile.encoding=UTF-8")
    command = build_command(tmp_path, tmp_path / "out", settings)
    assert command[:3] == ["java", "-Xmx512m", "-Dfile.encoding=UTF-8"]
    assert "--analyze" in command and "--configuration" not in command
    assert command[command.index("--reporter") + 1] == "json"

    config = tmp_path / "bsl.json"
    config.write_text("{}", encoding="utf-8")
    command = build_command(tmp_path, tmp_path / "out", Settings(bsl_ls_config=config))
    assert command[command.index("--configuration") + 1] == str(config)
