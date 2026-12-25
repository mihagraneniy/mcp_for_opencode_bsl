"""Настройки сервера из переменных окружения."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


SEVERITY_LEVELS = ("error", "warning", "info", "hint")
# UnknownMember: много ложных «метод не известен», их ловит проверка по справке.
# StyleElementConstructors: шрифт или цвет в коде — стиль, а не поломка модуля
DEFAULT_OVERRIDES = "UnknownMember=info;StyleElementConstructors=info"


def parse_overrides(text: str) -> tuple[tuple[str, str], ...]:
    """«Код=уровень;Код=уровень» → пары. «-» или пусто — без переназначений."""
    if text.strip() in ("", "-"):
        return ()
    allowed = ", ".join(SEVERITY_LEVELS)
    pairs: list[tuple[str, str]] = []
    for item in filter(str.strip, text.split(";")):
        code, sep, level = item.partition("=")
        code, level = code.strip(), level.strip().lower()
        if not sep or not code or level not in SEVERITY_LEVELS:
            raise ValueError(
                f"SEVERITY_OVERRIDES: неверный элемент «{item.strip()}», "
                f"нужно Код=уровень, уровень: {allowed}"
            )
        pairs.append((code, level))
    return tuple(pairs)


@dataclass(frozen=True)
class Settings:
    # Адрес и порт MCP-сервера внутри контейнера
    host: str = "127.0.0.1"
    port: int = 8000
    # Список проектов и корень, куда смонтированы выгрузки (путь в контейнере, POSIX)
    projects_file: Path = Path("projects.yaml")
    projects_root: str = "/projects"
    # Тот же корень на машине пользователя: нужен, чтобы переводить пути туда и обратно
    host_projects_root: str = ""
    # BSL Language Server
    java_bin: str = "java"
    java_opts: str = "-Xmx1g"
    bsl_ls_jar: Path = Path("/opt/bsl-ls/bsl-language-server.jar")
    bsl_ls_config: Path | None = None
    bsl_ls_version: str = "?"
    check_timeout: int = 180
    # Сколько диагностик показывать в одном ответе (слабой модели — немного)
    max_diagnostics: int = 20
    # Переназначение уровней диагностик BSL LS: UnknownMember даёт много ложных
    # «метод не известен», а неизвестные методы платформы ловит проверка по справке
    severity_overrides: tuple[tuple[str, str], ...] = parse_overrides(DEFAULT_OVERRIDES)
    # Qdrant: адрес (":memory:" — в памяти процесса, для тестов) и коллекция справки
    qdrant_url: str = "http://localhost:6333"
    help_collection: str = "onec_help"
    code_collection: str = "onec_code"
    calls_collection: str = "onec_calls"
    # MCP-сервер стандартов v8std в соседнем контейнере; пусто — его инструментов нет
    v8std_url: str = ""
    v8std_timeout: int = 60
    # Папка bin платформы с файлами *_ru.hbk (путь в контейнере) и тот же путь на машине
    # пользователя — из него берём номер версии
    platform_help_dir: Path = Path("/platform")
    host_platform_dir: str = ""
    platform_version: str = ""
    # Какие книги справки индексировать: контекст (типы и методы), язык, язык запросов
    help_books: tuple[str, ...] = ("shcntx", "shlang", "shquery")
    # OpenAI-совместимый endpoint эмбеддингов; пусто — только BM25
    embeddings_url: str = ""
    embeddings_model: str = ""
    embeddings_api_key: str = ""
    embeddings_query_prefix: str = ""
    embeddings_document_prefix: str = ""
    # Ограничения ответов для модели
    max_results: int = 5
    max_answer_chars: int = 6000

    @classmethod
    def from_env(cls) -> Settings:
        config = _env("BSL_LS_CONFIG")
        books = tuple(b.strip() for b in _env("HELP_BOOKS").split(",") if b.strip())
        return cls(
            host=_env("ONEC_MCP_HOST", "127.0.0.1"),
            port=_int("ONEC_MCP_PORT", 8000),
            projects_file=Path(_env("PROJECTS_FILE", "projects.yaml")),
            projects_root=_env("PROJECTS_ROOT", "/projects").rstrip("/") or "/",
            host_projects_root=_env("HOST_PROJECTS_ROOT"),
            java_bin=_env("JAVA_BIN", "java"),
            java_opts=_env("JAVA_OPTS", "-Xmx1g"),
            bsl_ls_jar=Path(_env("BSL_LS_JAR", "/opt/bsl-ls/bsl-language-server.jar")),
            bsl_ls_config=Path(config) if config else None,
            bsl_ls_version=_env("BSL_LS_VERSION", "?"),
            check_timeout=_int("CHECK_TIMEOUT", 180),
            max_diagnostics=_int("MAX_DIAGNOSTICS", 20),
            severity_overrides=parse_overrides(
                os.environ.get("SEVERITY_OVERRIDES", DEFAULT_OVERRIDES)
            ),
            qdrant_url=_env("QDRANT_URL", "http://localhost:6333"),
            help_collection=_env("HELP_COLLECTION", "onec_help"),
            code_collection=_env("CODE_COLLECTION", "onec_code"),
            calls_collection=_env("CALLS_COLLECTION", "onec_calls"),
            v8std_url=_env("V8STD_URL"),
            v8std_timeout=_int("V8STD_TIMEOUT", 60),
            platform_help_dir=Path(_env("PLATFORM_HELP_DIR", "/platform")),
            host_platform_dir=_env("HOST_PLATFORM_DIR"),
            platform_version=_env("PLATFORM_VERSION"),
            help_books=books or cls.help_books,
            embeddings_url=_env("EMBEDDINGS_URL"),
            embeddings_model=_env("EMBEDDINGS_MODEL"),
            embeddings_api_key=_env("EMBEDDINGS_API_KEY"),
            embeddings_query_prefix=os.environ.get("EMBEDDINGS_QUERY_PREFIX", ""),
            embeddings_document_prefix=os.environ.get("EMBEDDINGS_DOCUMENT_PREFIX", ""),
            max_results=_int("MAX_RESULTS", 5),
            max_answer_chars=_int("MAX_ANSWER_CHARS", 6000),
        )
