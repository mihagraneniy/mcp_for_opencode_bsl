"""Командная строка: запуск сервера и проверка кода без MCP-клиента."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .bsl_ls import BslLsError
from .check import CheckError, run_check
from .code import CodeError, CodeService
from .config import Settings
from .help import HelpError, HelpService
from .projects import ProjectError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="onec-mcp", description="MCP-сервер для 1С")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="запустить MCP-сервер (streamable HTTP, путь /mcp)")

    check = commands.add_parser("check", help="проверить BSL-код через BSL LS")
    source = check.add_mutually_exclusive_group(required=True)
    source.add_argument("--code", help="текст на BSL")
    source.add_argument("--path", help="файл .bsl или папка выгрузки")
    check.add_argument(
        "--diagnostic", help="показать все места диагностики с этим кодом (BSL LS или tx.*)"
    )
    check.add_argument(
        "--module", help="вид модуля для --code: объект, менеджер, форма, общий, команда"
    )
    check.add_argument("--project", help="имя проекта из projects.yaml")

    reindex = commands.add_parser("reindex", help="пересобрать индекс")
    targets = reindex.add_subparsers(dest="target", required=True)
    help_target = targets.add_parser("help", help="справка платформы из файлов *_ru.hbk")
    help_target.add_argument("--dir", type=Path, help="папка bin платформы (по умолч. /platform)")
    code_target = targets.add_parser("code", help="процедуры и функции выгрузок проектов")
    code_target.add_argument("--project", help="только этот проект (по умолчанию — все)")

    search = commands.add_parser("help-search", help="поиск по справке платформы")
    search.add_argument("query")
    search.add_argument("--kind")
    get = commands.add_parser("help-get", help="страница справки платформы")
    get.add_argument("type")
    get.add_argument("member", nargs="?")
    code_search = commands.add_parser("code-search", help="поиск по коду конфигурации")
    code_search.add_argument("query")
    code_search.add_argument("--project")
    code_search.add_argument("--module")

    callers = commands.add_parser("callers", help="где вызывается процедура или функция")
    callers.add_argument("method", help="Имя или Модуль.Имя")
    callers.add_argument("--module")
    callers.add_argument("--project")

    args = parser.parse_args(argv)
    settings = Settings.from_env()

    if args.command == "serve":
        from .server import build_server

        build_server(settings).run(transport="streamable-http")
        return 0

    if args.command in ("reindex", "help-search", "help-get", "code-search", "callers"):
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        return asyncio.run(_help_command(args, settings))

    try:
        result = asyncio.run(
            run_check(
                code=args.code,
                path=args.path,
                project=args.project,
                settings=settings,
                lookup=HelpService(settings),
                only_code=args.diagnostic,
                module=args.module,
            )
        )
    except (CheckError, ProjectError, BslLsError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    print(result.text)
    return 1 if result.errors else 0


async def _help_command(args: argparse.Namespace, settings: Settings) -> int:
    service = HelpService(settings)
    code = CodeService(settings)
    try:
        if args.command == "reindex" and args.target == "code":
            for code_report in await code.reindex(args.project):
                print(code_report.text())
        elif args.command == "code-search":
            print(await code.search(args.query, args.project, args.module))
        elif args.command == "callers":
            print(await code.callers(args.method, args.module, args.project))
        elif args.command == "reindex":
            report = await service.reindex(args.dir)
            print(report.text())
        elif args.command == "help-search":
            print(await service.search(args.query, args.kind))
        else:
            print(await service.get(args.type, args.member))
    except (HelpError, CodeError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
