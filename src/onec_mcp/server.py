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
from .v8std import SEARCH_TYPES, V8stdClient, V8stdError, V8stdService

INSTRUCTIONS = (
    "Сервер для разработки на 1С. После каждой правки модуля BSL вызывай check_code "
    "и исправляй ошибки, пока их не останется. Не уверен в методе или типе платформы — "
    "проверь его через help_search или help_get. Перед изменением экспортного метода "
    "найди его вызовы через find_callers."
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
V8STD_INSTRUCTIONS = (
    " Стандарты разработки 1С и диагностики (АПК, BSLLS, EDT) — инструменты v8std_*: "
    "v8std_search для поиска, v8std_explain_diagnostics для кодов из check_code."
)


def build_server(
    settings: Settings | None = None, *, v8std_client: V8stdClient | None = None
) -> FastMCP:
    settings = settings or Settings.from_env()
    if v8std_client is None and settings.v8std_url:
        v8std_client = V8stdClient(settings.v8std_url, timeout=settings.v8std_timeout)
    mcp = FastMCP(
        "onec-mcp",
        instructions=INSTRUCTIONS + (V8STD_INSTRUCTIONS if v8std_client else ""),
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
            "Проверить BSL-код: BSL Language Server, вызовы платформы по справке и форму "
            "транзакций. "
            "Передай code (текст модуля или фрагмента) или path (файл .bsl или папка "
            "выгрузки). Для code укажи module — вид модуля, иначе часть диагностик ложная. "
            "Возвращает ошибки и предупреждения со строками, замечания — счётчиками по кодам; "
            "все места одного кода (в том числе tx.*) — параметр diagnostic."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def check_code(
        code: Annotated[str | None, Field(description="Текст на BSL")] = None,
        path: Annotated[str | None, Field(description="Файл .bsl или папка")] = None,
        project: Annotated[str | None, Field(description="Имя проекта из list_projects")] = None,
        diagnostic: Annotated[
            str | None,
            Field(
                description="Код диагностики BSL LS или tx.*: показать все её места, "
                "включая свёрнутые"
            ),
        ] = None,
        module: Annotated[
            str | None,
            Field(description="Вид модуля для code: объект, менеджер, форма, общий, команда"),
        ] = None,
    ) -> str:
        try:
            result = await run_check(
                code=code,
                path=path,
                project=project,
                settings=settings,
                lookup=help_service,
                only_code=diagnostic,
                module=module,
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
        name="find_callers",
        description=(
            "Где вызывается процедура или функция конфигурации: модуль, вызывающая процедура, "
            "строка кода и путь:строка. Нужно перед изменением сигнатуры или поведения метода."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def find_callers(
        method: Annotated[
            str,
            Field(description="Имя метода или Модуль.Метод: ОбщегоНазначения.ПолучитьДанные"),
        ],
        module: Annotated[
            str | None,
            Field(description="Модуль метода, если не указан в method: ОбщегоНазначения"),
        ] = None,
        project: Annotated[str | None, Field(description="Имя проекта из list_projects")] = None,
    ) -> str:
        try:
            return await code_service.callers(method, module, project)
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

    if v8std_client is not None:
        _register_v8std(
            mcp,
            V8stdService(
                v8std_client,
                max_results=settings.max_results,
                max_chars=settings.max_answer_chars,
            ),
        )
    return mcp


def _register_v8std(mcp: FastMCP, service: V8stdService) -> None:
    """Инструменты стандартов v8std: те же имена, короткие ответы."""

    async def guarded(call) -> str:
        try:
            return await call
        except V8stdError as error:
            return f"Ошибка: {error}"

    @mcp.tool(
        name="v8std_search",
        description=(
            "Найти стандарты разработки 1С, диагностики (АПК, BSLLS, EDT) и приёмы "
            "на v8std.ru по вопросу, теме или коду. Возвращает до 5 страниц с id."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def v8std_search(
        query: Annotated[str, Field(description="Вопрос, тема, код диагностики")],
        types: Annotated[
            list[str] | None,
            Field(description="Типы страниц: " + ", ".join(SEARCH_TYPES) + ". Можно не указывать"),
        ] = None,
    ) -> str:
        return await guarded(service.search(query, types))

    @mcp.tool(
        name="v8std_get_page",
        description="Текст страницы v8std (Markdown) по id, псевдониму или адресу из v8std_search.",
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def v8std_get_page(
        page: Annotated[str, Field(description="id, псевдоним или адрес страницы")],
    ) -> str:
        return await guarded(service.get_page(page))

    @mcp.tool(
        name="v8std_get_related",
        description="Связанные страницы v8std: стандарты диагностики, диагностики стандарта.",
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def v8std_get_related(
        page: Annotated[str, Field(description="id, псевдоним или адрес страницы")],
        relations: Annotated[
            list[str] | None,
            Field(description="Виды связей: standard, diagnostic, edt_check, related"),
        ] = None,
    ) -> str:
        return await guarded(service.get_related(page, relations))

    @mcp.tool(
        name="v8std_explain_snippet",
        description=(
            "Подобрать стандарты и диагностики v8std к фрагменту кода BSL или запроса "
            "(одна процедура, до 4000 символов). Это подсказка, а не анализ кода."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def v8std_explain_snippet(
        snippet: Annotated[str, Field(description="Фрагмент кода BSL или текста запроса")],
        language: Annotated[str, Field(description="auto, bsl или sdbl")] = "auto",
    ) -> str:
        return await guarded(service.explain_snippet(snippet, language))

    @mcp.tool(
        name="v8std_explain_diagnostics",
        description=(
            "Объяснить коды диагностик: bslls:Код (из check_code), АПК:номер, v8cs:id. "
            "Возвращает суть и связанные стандарты."
        ),
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def v8std_explain_diagnostics(
        codes: Annotated[list[str], Field(description="Коды, например [\"bslls:LineLength\"]")],
    ) -> str:
        return await guarded(service.explain_diagnostics(codes))
