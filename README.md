# onec-mcp

MCP-сервер для разработки на 1С:Предприятие 8.3. Дополняет набор скиллов
[open_code_skills](https://github.com/mihagraneniy/open_code_skills) тем, что скиллы сделать
не могут: проверкой BSL через BSL Language Server, справкой платформы и поиском по коду.

Статус: ранняя версия. Готовы все пять инструментов; требования —
[docs/requirements.md](docs/requirements.md).

## Инструменты

| Инструмент | Что делает |
|---|---|
| `check_code(code? \| path?, project?, diagnostic?)` | Проверка BSL через BSL LS 1.0.7 и вызовов платформы по справке: ошибки и предупреждения со строками, замечания и подсказки — счётчиками по кодам (`diagnostic` — все места одного кода) |
| `help_search(query, kind?)` | Поиск типов, методов, свойств и событий платформы по словам (до 5 записей) |
| `help_get(type, member?)` | Страница справки: синтаксис, параметры, доступность, пример |
| `code_search(query, project?, module?)` | Поиск процедур и функций конфигурации: модуль, сигнатура, комментарий, `путь:строки` |
| `list_projects()` | Проекты из `projects.yaml` и сколько их процедур в индексе |
| `v8std_search`, `v8std_get_page`, `v8std_get_related`, `v8std_explain_snippet`, `v8std_explain_diagnostics` | Стандарты разработки 1С и диагностики с [v8std.ru](https://v8std.ru) (сервер [zeegin/v8std](https://github.com/zeegin/v8std)) |

Все инструменты доступны по одному адресу `/mcp`: сервер v8std работает в соседнем
контейнере, onec-mcp пересылает ему вызовы и сокращает ответы под небольшую модель.

## Запуск

Установка через агента opencode — по шагам из [INSTALL.md](INSTALL.md). Вручную:

Нужны Docker и Docker Compose v2.

```powershell
Copy-Item .env.example .env              # укажите PROJECTS_ROOT и PLATFORM_BIN
Copy-Item projects.example.yaml projects.yaml
docker compose up -d --build
docker compose exec onec-mcp onec-mcp reindex help
docker compose exec onec-mcp onec-mcp reindex code
```

Справка платформы берётся локально: в контейнер только для чтения монтируется папка `bin`
установленной 1С (`PLATFORM_BIN` в `.env`). Если Docker работает на машине без 1С,
скопируйте с машины с платформой три файла `shcntx_ru.hbk`, `shlang_ru.hbk`, `shquery_ru.hbk`
в любую папку и укажите её в `PLATFORM_BIN`. В имени папки лучше оставить номер версии
(например `C:/1c/help/8.5.1.1529`): из него берётся версия для ответов.

Сервер стандартов v8std при первом запуске скачивает индекс с v8std.ru (нужен интернет) и
хранит его в томе `v8std-cache`. Отключить его: `V8STD_URL=` в `.env`.

`reindex help` читает справку установленной платформы (`PLATFORM_BIN`, файлы `shcntx_ru.hbk`,
`shlang_ru.hbk`, `shquery_ru.hbk`) и складывает её в Qdrant. Запускайте после установки
и после смены версии платформы. `reindex code` разбирает модули выгрузок всех проектов
(вместе с расширениями) на процедуры и функции; `reindex code --project erp` обновляет один
проект, не трогая остальные. Запускайте после новой выгрузки конфигурации. Индексы хранятся
в `./data/qdrant`.

Поиск по умолчанию — по словам (BM25). Если задать в `.env` `EMBEDDINGS_URL` и
`EMBEDDINGS_MODEL` (OpenAI-совместимый endpoint), поиск станет гибридным: слова и смысл.
После смены настроек эмбеддингов переиндексируйте справку и весь код (`reindex code` без
`--project`).

Сервер слушает `http://127.0.0.1:8000/mcp` (streamable HTTP). Подключение к opencode:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "onec": { "type": "remote", "url": "http://127.0.0.1:8000/mcp", "enabled": true }
  }
}
```

Проверка без MCP-клиента:

```powershell
docker compose exec onec-mcp onec-mcp check --code "Процедура Тест() КонецПроцедуры"
docker compose exec onec-mcp onec-mcp help-search "найти строку в таблице значений"
docker compose exec onec-mcp onec-mcp help-get ТаблицаЗначений Найти
docker compose exec onec-mcp onec-mcp code-search "расчёт НДС" --project erp
```

## Проверка вызовов платформы

Ответ `check_code` рассчитан на небольшую модель: ошибки и предупреждения идут списком (не
больше `MAX_DIAGNOSTICS`), а стилевые замечания и подсказки сворачиваются в счётчики по кодам,
например «Typo ×12, LineLength ×3». Все места одного кода — `check_code(..., diagnostic="Typo")`.
Уровни можно переназначить в `SEVERITY_OVERRIDES`; по умолчанию `UnknownMember` понижен до
info: BSL LS часто ошибочно считает неизвестными методы глобальных общих модулей и формы, а
настоящие неизвестные методы платформы ловит проверка по справке ниже. Приём взят из
[bsl-ls-mcp](https://github.com/Vladimirov-Maxim/bsl-ls-mcp) (MIT).

Кроме BSL LS, `check_code` сверяет со справкой платформы то, что можно проверить без вывода
типов:

- вызовы без объекта, `Имя(...)`: имя должно быть процедурой этого модуля, глобальным методом
  платформы, методом глобального общего модуля проекта или методом какого-либо типа платформы
  (так не ругаемся на методы формы и объекта вроде `Закрыть()` или `Записать()`);
- `Новый Тип`: тип должен быть в справке.

Находки — предупреждения, на код возврата не влияют. Глобальные общие модули берутся из
выгрузки проекта (`CommonModules/*.xml` с `<Global>true</Global>`), поэтому для текста кода
передавайте `project`, если проектов несколько. Для папок больше 500 модулей эта проверка
пропускается. Если справка не проиндексирована, проверка тоже пропускается, а в ответе
сказано, что сделать.

## Настройки BSL LS

`config/bsl-language-server.json` передаётся в BSL LS как `--configuration`. Чтобы проверять
так же, как ревью в open_code_skills, замените его содержимое гейтовым конфигом
`skills/1c-code-review/assets/bsl-ls-gate.json`.

## Разработка

```powershell
pip install -e ".[dev]"
ruff check .
pytest -m "not integration and not qdrant"
```

Интеграционные тесты (`pytest -m integration`) запускают настоящий BSL LS: нужны Java 21 и путь
к jar в `BSL_LS_JAR`. Тесты `pytest -m qdrant` работают с настоящим Qdrant по адресу из
`QDRANT_TEST_URL`. Справка в тестах синтетическая: файлы `.hbk` собирает
`tests/help_fixture.py`, файлы платформы 1С в репозиторий не кладутся. В CI всё это
прогоняется автоматически.

## Лицензия

MIT. BSL Language Server распространяется под LGPL-3.0 и скачивается при сборке образа.
