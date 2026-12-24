"""MCP-сервер: инструменты и их описания для модели."""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .bsl_ls import BslLsError
from .check import CheckError, run_check
from .code import CodeError, CodeService
from .config import Settings
from .help import KIND_NAMES, HelpError, HelpService
from .projects import ProjectError, load_projects, to_host_path

INSTRUCTIONS = (
    "Сервер для разработки на 1С. После каждой правки модуля BSL вызывай check_code "
    "и исправляй ошибки, пока их не останется. Не уверен в методе или типе платформы — "
    "проверь его через help_search или help_get."
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def build_server(settings: Settings | None = None) -> FastMCP:
    settings = settings or Settings.from_env()
    mcp = FastMCP(
        "onec-mcp",
        instructions=INSTRUCTIONS,
        host=settings.host,
        port=settings.port,
        stateless_http=True,
        json_response=True,
    )
    help_service = HelpService(settings)
    code_service = CodeService(settings)

    @mcp.tool(
        name="check_code",
        description=(
            "Проверить BSL-код: BSL Language Server и вызовы платформы по справке. "
            "Передай code (текст модуля или фрагмента) или path (файл .bsl или папка "
            "выгрузки). Возвращает ошибки и предупреждения со строками."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def check_code(
        code: Annotated[str | None, Field(description="Текст на BSL")] = None,
        path: Annotated[str | None, Field(description="Файл .bsl или папка")] = None,
        project: Annotated[str | None, Field(description="Имя проекта из list_projects")] = None,
    ) -> str:
        try:
            result = await run_check(
                code=code, path=path, project=project, settings=settings, lookup=help_service
            )
        except (CheckError, ProjectError, BslLsError) as error:
            return f"Ошибка: {error}"
        return result.text

    @mcp.tool(
        name="help_search",
        description=(
            "Найти в справке платформы 1С тип, метод, свойство или событие по словам "
            "(например «поиск строки в таблице значений»). Возвращает до 5 записей."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def help_search(
        query: Annotated[str, Field(description="Что ищем, словами или именем")],
        kind: Annotated[
            str | None,
            Field(description="Вид записи: " + ", ".join(KIND_NAMES) + ". Можно не указывать"),
        ] = None,
    ) -> str:
        try:
            return await help_service.search(query, kind)
        except HelpError as error:
            return f"Ошибка: {error}"

    @mcp.tool(
        name="help_get",
        description=(
            "Страница справки платформы 1С: синтаксис, параметры, возвращаемое значение, "
            "доступность (клиент/сервер), пример. Метод типа: type=\"ТаблицаЗначений\", "
            "member=\"Найти\". Глобальный метод или тип: только type."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def help_get(
        type: Annotated[str, Field(description="Тип или глобальный метод (рус. или англ.)")],
        member: Annotated[str | None, Field(description="Метод, свойство или событие типа")] = None,
    ) -> str:
        try:
            return await help_service.get(type, member)
        except HelpError as error:
            return f"Ошибка: {error}"

    @mcp.tool(
        name="code_search",
        description=(
            "Найти процедуры и функции в коде конфигурации по словам и смыслу "
            "(например «расчёт НДС в документе реализации»). Возвращает до 5 мест: "
            "модуль, сигнатуру, комментарий и путь:строки. Текст читай из файла."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def code_search(
        query: Annotated[str, Field(description="Что ищем, словами или именем процедуры")],
        project: Annotated[str | None, Field(description="Имя проекта из list_projects")] = None,
        module: Annotated[
            str | None,
            Field(description="Объект или модуль: ОбщегоНазначения, Справочник.Товары"),
        ] = None,
    ) -> str:
        try:
            return await code_service.search(query, project, module)
        except CodeError as error:
            return f"Ошибка: {error}"

    @mcp.tool(
        name="list_projects",
        description="Список проектов 1С (выгрузок конфигураций), доступных серверу.",
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def list_projects() -> str:
        try:
            projects = load_projects(settings.projects_file, settings.projects_root)
        except ProjectError as error:
            return f"Ошибка: {error}"
        if not projects:
            return "Проекты не настроены: заполните projects.yaml."
        try:
            counts: dict[str, int] | None = await code_service.counts()
        except CodeError:
            counts = None  # Qdrant недоступен — список проектов всё равно покажем
        lines = ["Проекты:"]
        for project in projects.values():
            where = to_host_path(
                project.path,
                root=settings.projects_root,
                host_root=settings.host_projects_root,
            )
            extra = f", расширений: {len(project.extensions)}" if project.extensions else ""
            if counts is not None:
                indexed = counts.get(project.name, 0)
                extra += f", в индексе процедур: {indexed}" if indexed else ", не проиндексирован"
            lines.append(f"- {project.name}: {where}{extra}")
        return "\n".join(lines)

    return mcp
