# Установка onec-mcp (инструкция для агента opencode)

Этот файл написан для агента: выполняй шаги по порядку. Команды даны для PowerShell
(Windows); на Linux и macOS используй те же команды без `.exe`. Не меняй ничего, что
не названо в шагах, и не продолжай, если шаг не удался: покажи пользователю ошибку.

Итог установки — один MCP-адрес `http://127.0.0.1:8000/mcp` в `opencode.json`. За ним
три контейнера: `onec-mcp` (сервер), `onec-mcp-qdrant` (индексы) и `onec-mcp-v8std`
(стандарты разработки с v8std.ru).

## 1. Проверь окружение

```powershell
docker version
docker compose version
git --version
```

Нужны Docker с запущенным движком и Compose v2. Если чего-то нет — остановись и попроси
пользователя установить Docker Desktop (Windows, macOS) или Docker Engine (Linux).
Сам ничего не устанавливай.

Если репозиторий ещё не скачан:

```powershell
git clone https://github.com/mihagraneniy/mcp_for_opencode_bsl.git onec-mcp
cd onec-mcp
```

Все следующие команды выполняй в корне репозитория.

## 2. Спроси у пользователя

Задай вопросы одним сообщением и дождись ответов:

1. **Папка `bin` платформы 1С**, например `C:/Program Files/1cv8/8.5.1.1529/bin`. В ней
   должны быть файлы `shcntx_ru.hbk`, `shlang_ru.hbk`, `shquery_ru.hbk`. Если на этой
   машине нет 1С, пусть пользователь скопирует эти три файла в папку с номером версии в
   имени (например `C:/1c/help/8.5.1.1529`) и назовёт её.
2. **Общая папка с выгрузками конфигураций**, например `C:/1c/dumps`, и **проекты** в ней:
   имя, путь к выгрузке относительно этой папки, пути к выгрузкам расширений (если есть).
   Выгрузка делается в Конфигураторе: «Конфигурация → Выгрузить конфигурацию в файлы».
3. **Endpoint эмбеддингов** (необязательно): OpenAI-совместимый адрес и модель, например
   LM Studio `http://host.docker.internal:1234/v1`. Без него поиск только по словам.
4. **Путь к open_code_skills** (необязательно): чтобы проверять код тем же набором правил
   BSL LS, что и скилл ревью.
5. **Нужны ли стандарты v8std** (по умолчанию да). При первом запуске v8std скачивает
   индекс с v8std.ru, поэтому нужен интернет.

Проверь ответы сам: папка `bin` существует и в ней есть `shcntx_ru.hbk`; папка выгрузок
существует; у каждого проекта в его папке есть `Configuration.xml`.

```powershell
Test-Path "<bin>/shcntx_ru.hbk"
Test-Path "<папка выгрузок>/<путь проекта>/Configuration.xml"
```

## 3. Заполни настройки

```powershell
Copy-Item .env.example .env
Copy-Item projects.example.yaml projects.yaml
```

В `.env` замени значения (косая черта `/` подходит и для Windows, кавычки не нужны):

- `PROJECTS_ROOT` — папка с выгрузками;
- `PLATFORM_BIN` — папка `bin` платформы или папка с тремя файлами справки;
- если есть эмбеддинги: `EMBEDDINGS_URL`, `EMBEDDINGS_MODEL`, при необходимости
  `EMBEDDINGS_API_KEY`; для моделей e5 ещё `EMBEDDINGS_QUERY_PREFIX=query: ` и
  `EMBEDDINGS_DOCUMENT_PREFIX=passage: `;
- если v8std не нужен: раскомментируй строку `V8STD_URL=` (пустое значение).

`projects.yaml` перепиши под проекты пользователя. Пути — относительно `PROJECTS_ROOT`:

```yaml
projects:
  - name: erp
    path: erp/cf
    extensions:
      - erp/ext/МоёРасширение
```

Если пользователь дал путь к open_code_skills, замени содержимое
`config/bsl-language-server.json` содержимым
`<open_code_skills>/skills/1c-code-review/assets/bsl-ls-gate.json`.

Файлы `.env` и `projects.yaml` в git не попадают — так и должно быть.

## 4. Запусти контейнеры

```powershell
docker compose up -d --build
docker compose ps
```

Первая сборка скачивает образы и BSL LS — это несколько минут. Все три контейнера
должны быть в состоянии `running`; `onec-mcp-v8std` становится `healthy` в течение пары
минут после первого запуска (качает индекс). Если контейнер перезапускается, покажи
пользователю `docker compose logs --tail 50 <имя сервиса>`.

На Windows папки должны быть на диске, доступном Docker Desktop (по умолчанию доступны
все локальные диски при работе через WSL 2).

## 5. Проиндексируй справку и код

```powershell
docker compose exec onec-mcp onec-mcp reindex help
docker compose exec onec-mcp onec-mcp reindex code
```

`reindex help` занимает около минуты и печатает число записей (для 8.5 — около 26 тысяч).
`reindex code` для большой конфигурации может идти несколько минут, с эмбеддингами —
дольше. Предупреди об этом пользователя заранее.

## 6. Подключи к opencode

Добавь сервер в `opencode.json` (или `opencode.jsonc`): в проекте пользователя или в общем
файле `~/.config/opencode/opencode.json` — спроси, куда. Формат OpenCode V2: серверы лежат в
`mcp.servers`. Если там уже есть записи, добавь `onec` рядом, не трогая остальные. Если проект
собран из open_code_skills, запись `onec` в его `opencode.jsonc` уже есть — ничего не добавляй.
Образец — `opencode.example.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "onec": {
        "type": "remote",
        "url": "http://127.0.0.1:8000/mcp",
        "codemode": false,
        "timeout": { "execution": 300000 }
      }
    }
  }
}
```

- `codemode: false` — инструменты видны модели напрямую, под именами `onec_check_code` и т.д.;
- `timeout` — объект, `execution` в миллисекундах: проверка большой папки идёт минутами;
- выключить запись, не удаляя: `"disabled": true` (поля `enabled` в V2 нет).

Если раньше v8std был подключён отдельной записью (например `http://127.0.0.1:18766/mcp`),
предложи пользователю выключить её через `"disabled": true`: его инструменты теперь приходят
через `onec`, и дубли сбивают модель. Отдельно запущенный контейнер v8std можно остановить — порты не
конфликтуют, но он больше не нужен.

## 7. Проверь, что всё работает

Без MCP-клиента:

```powershell
docker compose exec onec-mcp onec-mcp help-get ТаблицаЗначений Найти
docker compose exec onec-mcp onec-mcp check --code "Процедура Тест( КонецПроцедуры"
docker compose exec onec-mcp onec-mcp code-search "запись документа"
$body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/mcp -ContentType "application/json" -Headers @{Accept = "application/json, text/event-stream"} -Body $body | ConvertTo-Json -Depth 5
```

Ожидаемо: страница справки с синтаксисом; у `check` — раздел «Синтаксис — модуль не скомпилируется»; у `code-search` —
список процедур с путями; ответ `initialize` содержит `"onec-mcp"`.

Затем попроси пользователя перезапустить opencode и вызови инструменты: `list_projects`
(проекты видны и проиндексированы), `help_search` с запросом «текущая дата»,
`check_code` с заведомо ошибочным кодом, `v8std_search` с запросом «модальные окна»
(если v8std включён). Покажи пользователю краткий итог.

## Обновление

```powershell
git pull
docker compose up -d --build
docker compose exec onec-mcp onec-mcp reindex help
docker compose exec onec-mcp onec-mcp reindex code
```

Переиндексация нужна после смены версии платформы, новой выгрузки конфигурации, смены
настроек эмбеддингов и обновлений, которые меняют поиск (о них сказано в описании коммита).
Один проект: `reindex code --project <имя>`.

## Если что-то не так

| Симптом | Что делать |
|---|---|
| «справка не проиндексирована» / «код не проиндексирован» | Шаг 5 |
| «нет связи с Qdrant» | `docker compose ps`, `docker compose logs qdrant` |
| «сервер стандартов v8std недоступен» | `docker compose logs v8std`: нужен интернет для первой загрузки индекса |
| `Путь ... ведёт за пределы папки с выгрузками` | Путь должен быть внутри `PROJECTS_ROOT` |
| BSL LS не укладывается во время | Увеличь `CHECK_TIMEOUT` и `JAVA_OPTS=-Xmx2g` в `.env`, затем `docker compose up -d` |
| opencode не видит инструменты | Проверь адрес в `opencode.json` и `docker compose ps`; перезапусти opencode |
