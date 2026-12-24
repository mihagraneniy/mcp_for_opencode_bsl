# Обзор: открытые MCP-серверы для 1С

Дата: 2026-12-22. Цель — написать с нуля пять своих MCP-серверов для opencode вместо закрытых образов `comol/*`:
HelpSearch, CodeMetadataSearch, SSLSearch, TemplatesSearch, SyntaxCheck.

Данные собраны по README и истории коммитов на GitHub, репозитории не клонировались. Звёзды и даты могли измениться.

## 1. Что делали закрытые серверы (по PDF из курса)

| Сервер | Порт | Вход | Суть |
|---|---|---|---|
| HelpSearchServer | 8003 | папка `bin` платформы | RAG по справке платформы своей версии |
| CodeMetadataSearchServer | 8000 | текстовый отчёт по конфигурации + выгрузка в файлы / EDT | поиск по метаданным, справке конфигурации, паттернам кода |
| SSLSearchServer | 8008 | версия БСП (`SSL_VERSION`) | поиск по справке БСП |
| TemplatesSearchServer | 8004 | встроенная база + свои шаблоны, веб-редактор `/extend/` | поиск шаблонов кода (часть с fastcode.im) |
| SyntaxCheckServer | 8002 | код | проверка через BSL Language Server |

Общее: ChromaDB, эмбеддинги `intfloat/multilingual-e5-small` или OpenAI-совместимый API (LM Studio, Qwen3 Embedding 4B/8B), флаги `RESET_DATABASE` / `RESET_CACHE` / `USESSE`, первая индексация до нескольких часов.

## 2. Открытые аналоги

### Справка платформы (.hbk)

| Репозиторий | Лицензия | Стек | Транспорт | Как устроен |
|---|---|---|---|---|
| [Desko77/mcp-bsl-platform-help-context](https://github.com/Desko77/mcp-bsl-platform-help-context) | MIT | Python 3.10+, fastmcp | stdio / SSE / streamable HTTP | читает `shcntx_ru.hbk` или JSON; поиск keyword / semantic / hybrid; встроенный Qdrant; эмбеддер `ai-forever/ru-en-RoSBERTa`, реранкер `DiTy/cross-encoder-russian-msmarco`; RRF k=60. 9 инструментов: search, info, get_member, get_members, get_constructors, get_platform_info, get_coding_guideline, get_strict_typing_info, search_strict_typing. Последний коммит: 21.09.2026 |
| [alkoleft/mcp-bsl-platform-context](https://github.com/alkoleft/mcp-bsl-platform-context) | MIT | Kotlin, Spring AI, Java 17 | stdio / SSE | собственный парсер HBK, нечёткий поиск без векторов. 5 инструментов: search, info, getMember, getMembers, getConstructors. Последний коммит: 10.03.2026 |
| [shultzMAN87/mcp_for-1C](https://github.com/shultzMAN87/mcp_for-1C) (platform-help) | MIT | Python | streamable HTTP | копирует `*_ru.hbk` из `bin`, индексация 1,5–2 ч на CPU, Qdrant, E5, гибрид dense + BM25 с RRF |
| [lyzhenko/mcp-1c](https://github.com/lyzhenko/mcp-1c) | ? | ? | ? | методы, типы, сигнатуры из .hbk, кэш пересобирается при смене платформы |
| [Regsorm/bsl-context](https://github.com/Regsorm/bsl-context) | ? | ? | ? | справка из .hbk + проверка, что методы и перечисления существуют в платформе |
| [rzateev/onec-help-mcp](https://github.com/rzateev/onec-help-mcp), [Antonio1C/1c-syntax-helper-mcp](https://github.com/Antonio1C/1c-syntax-helper-mcp) | ? | ? | ? | несколько версий платформы, BM25 + semantic; Elasticsearch, общий сервер для команды |

Вывод: формат .hbk уже разобран в открытом коде (MIT), можно взять за образец. Файл `shcntx_ru.hbk` распространять нельзя, он берётся из установленной платформы.

### Метаданные и код конфигурации

| Репозиторий | Лицензия | Стек | Вход | Как устроен |
|---|---|---|---|---|
| [shultzMAN87/mcp_for-1C](https://github.com/shultzMAN87/mcp_for-1C) (metadata-graph) | MIT | Python, Neo4j | XML-выгрузка | граф метаданных и вызовов, 18 инструментов (объекты, реквизиты, ссылки, пути связей, вызывающие и вызываемые, мёртвый код) |
| [AzeevAN/mcp-1c](https://github.com/AzeevAN/mcp-1c) | Apache-2.0 | Python, Docker | выгрузка из Конфигуратора или обработка-экспортёр, `.hbk` | 15 инструментов: search_objects, search_procedures, get_procedure, get_callers, get_related, compare_configurations, search_syntax, роли. Streamable HTTP. Активен (11.2026) |
| [feenlace/mcp-1c](https://github.com/feenlace/mcp-1c) | MIT | Go, один бинарник | XML-выгрузка / живая база через HTTP-сервис или обработку | около 20 инструментов, BM25 без векторов, stdio. Очень активен (12.2026) |
| [ROCTUP/1c-mcp-metacode](https://github.com/ROCTUP/1c-mcp-metacode) | AGPL-3.0 | Python, Neo4j, tree-sitter-bsl | отчёт .txt + XML-выгрузка | граф, полнотекстовый / векторный / гибридный поиск, LLM пишет описания объектов. Копировать код нельзя без AGPL |
| [Regsorm/code-index-mcp](https://github.com/Regsorm/code-index-mcp), [aleksandrgradoboev-svg/gyrfalcon](https://github.com/aleksandrgradoboev-svg/gyrfalcon) | ? | Rust, SQLite | выгрузки Конфигуратора / EDT | детерминированный индекс кода и метаданных |
| [Arman-Kudaibergenov/bsl-atlas](https://github.com/Arman-Kudaibergenov/bsl-atlas) | ? | Python, SQLite FTS | выгрузка | быстрый режим FTS + опциональный векторный поиск |
| [vladimir-kharin/1c_mcp](https://github.com/vladimir-kharin/1c_mcp), [infaton/MCP35](https://infostart.ru/1c/articles/2712602/) | ? | расширение .cfe | живая база | MCP внутри самой 1С |

Вывод: два подхода — граф (Neo4j) и индекс (SQLite / FTS + векторы). Вход почти везде — XML-выгрузка в файлы, а не текстовый отчёт.

### Справка БСП

| Репозиторий | Лицензия | Как устроен |
|---|---|---|
| [VVi3ard/BSP_Documentation](https://github.com/VVi3ard/BSP_Documentation) | нет | плагин Codex, документация БСП 3.1.11 в SQLite с векторами `qwen3-embedding-8b` через OpenRouter, откуда взят текст — не указано |

Открытого сервера нет. Документация БСП — материал 1С, распространять её нельзя. Свой вариант: индексировать программный интерфейс БСП из собственной выгрузки конфигурации (общие модули, `#Область ПрограммныйИнтерфейс`, комментарии-описания методов), плюс при наличии — документацию из своего дистрибутива БСП, локально.

### Шаблоны кода

- Открытых серверов нет. В каталоге есть только `1c-templates-mcp` (2200+ сниппетов, не GitHub, лицензия неизвестна).
- fastcode.im — лицензия неизвестна, выкачивать нельзя.
- [zeegin/v8std](https://github.com/zeegin/v8std) — стандарты разработки 1С, CC0, можно использовать свободно.
- TextTemplatesFor1C (alexkmbk) — шаблоны автозамены, лицензию надо проверить.

Вывод: база шаблонов своя (YAML / Markdown) + v8std.

### Проверка синтаксиса

| Репозиторий | Лицензия | Как устроен |
|---|---|---|
| [1c-syntax/bsl-language-server](https://github.com/1c-syntax/bsl-language-server) | LGPL-3.0 | v1.0.7, Java 21+. `java -jar bsl-language-server.jar --analyze --srcDir ./src --reporter json`; режимы LSP (stdio / websocket), format |
| [IliasNizamutdinov/1C-Language-Server-MCP-for-Cursor-and-OpenCode](https://github.com/IliasNizamutdinov/1C-Language-Server-MCP-for-Cursor-and-OpenCode) | MIT | Python-обёртка BSL LS 1.0.7 для Cursor и opencode, stdio. Инструменты: check_bsl_file, check_bsl_code, check_bsl_files, check_bsl_project |
| [shultzMAN87/mcp_for-1C](https://github.com/shultzMAN87/mcp_for-1C) (bsl-checker) | MIT | обёртка BSL LS в Docker, 4 инструмента |
| [yavityai/1C_SyntaxChecker](https://github.com/yavityai/1C_SyntaxChecker) | ? | BSL LS 0.29, JSON с ошибками, список правил |
| [itrous/bsl-analyzer](https://github.com/itrous/bsl-analyzer) | ? | линтер на Rust, LSP + MCP, 180 диагностик |
| [SteelMorgan/mcp-bsl-lsp-bridge](https://github.com/SteelMorgan/mcp-bsl-lsp-bridge) | ? | мост к BSL LS: навигация, диагностика, рефакторинг |

Ограничение: BSL LS проверяет язык, но не знает объектов платформы и конфигурации. Проверку «метод существует» делает Regsorm/bsl-context по справке .hbk.

## 3. Ближайший готовый комплект

[shultzMAN87/mcp_for-1C](https://github.com/shultzMAN87/mcp_for-1C) — MIT, Python (FastMCP), один compose, streamable HTTP, порты на 127.0.0.1:
metadata-graph (8001, Neo4j), bsl-checker (8002), platform-help (8003, Qdrant + E5), query-builder (8009), v8std-mcp (8765). Нет БСП и шаблонов. Требует Docker Desktop с 8 ГБ RAM.

Каталоги: [Untru/1c-mcp](https://github.com/Untru/1c-mcp), [aitools1c.dev](https://aitools1c.dev/tools/).

## 4. Черновик архитектуры (до уточнения требований)

- Python 3.12, официальный MCP SDK, streamable HTTP `/mcp`, в opencode — `remote`.
- Общая библиотека: клиент эмбеддингов (локальная модель или OpenAI-совместимый API), гибридный поиск dense + BM25 с RRF, один Qdrant.
- Серверы: help 8003, code-metadata 8000, ssl 8008, templates 8004, syntax 8002 — в одном compose.
- Порядок: каркас → syntax → help → code-metadata → ssl → templates.
