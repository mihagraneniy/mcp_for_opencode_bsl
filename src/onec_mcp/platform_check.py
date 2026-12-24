"""check_code, уровень 2: обращения к платформе по индексу справки.

Без вывода типов проверяем только то, что можно проверить надёжно:
- вызовы без объекта — Имя(...): это процедура модуля, глобальный метод платформы,
  метод глобального общего модуля или метод контекста (формы, объекта);
- создание объектов — Новый Тип: тип обязан быть в справке платформы.
Находки — предупреждения, а не ошибки.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .search import normalize

MAX_NAMES = 2000
_IDENT = re.compile(r"[A-Za-zА-Яа-яЁё_][0-9A-Za-zА-Яа-яЁё_]*")
_NUMBER = re.compile(r"[0-9][0-9.]*")
_DEFINE = {"процедура", "функция", "procedure", "function"}
_NEW = {"новый", "new"}
# Слова языка, после которых может стоять скобка: это не вызовы
KEYWORDS = {
    *_DEFINE,
    *_NEW,
    "если", "тогда", "иначеесли", "иначе", "конецесли", "для", "каждого", "из", "по",
    "пока", "цикл", "конеццикла", "конецпроцедуры", "конецфункции", "перем",
    "перейти", "возврат", "продолжить", "прервать", "и", "или", "не", "попытка",
    "исключение", "вызватьисключение", "конецпопытки", "выполнить", "знач", "экспорт",
    "истина", "ложь", "неопределено", "null", "асинх", "ждать", "добавитьобработчик",
    "удалитьобработчик",
    "if", "then", "elsif", "else", "endif", "for", "each", "in", "to", "while", "do",
    "enddo", "endprocedure", "endfunction", "var", "goto", "return", "continue", "break",
    "and", "or", "not", "try", "except", "raise", "endtry", "execute", "val", "export",
    "true", "false", "undefined", "async", "await", "addhandler", "removehandler",
}  # fmt: skip
_EXPORTED = re.compile(
    r"^[ \t]*(?:(?:Асинх|Async)\s+)?(?:Процедура|Функция|Procedure|Function)\s+"
    r"([A-Za-zА-Яа-яЁё_][0-9A-Za-zА-Яа-яЁё_]*)\s*\([^)]*\)\s*(?:Экспорт|Export)\b",
    re.IGNORECASE | re.MULTILINE,
)
_GLOBAL_FLAG = re.compile(r"<Global>\s*true\s*</Global>", re.IGNORECASE)


@dataclass(frozen=True)
class Token:
    kind: str  # id, punct, str
    value: str
    line: int
    column: int


def lex(text: str) -> list[Token]:
    """Лексер BSL без комментариев, строк, дат, директив (#) и аннотаций (&)."""
    tokens: list[Token] = []
    i, line, line_start, length = 0, 1, 0, len(text)
    while i < length:
        char = text[i]
        if char == "\n":
            line, line_start, i = line + 1, i + 1, i + 1
        elif char in " \t\r\ufeff\xa0":
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = length if end < 0 else end
        elif char == '"':
            start_line, column = line, i - line_start + 1
            i += 1
            while i < length:
                if text[i] == '"':
                    if i + 1 < length and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                if text[i] == "\n":
                    line, line_start = line + 1, i + 1
                i += 1
            tokens.append(Token("str", "", start_line, column))
        elif char == "'":
            end = text.find("'", i + 1)
            newline = text.find("\n", i + 1)
            i = (end + 1) if end >= 0 and (newline < 0 or end < newline) else i + 1
        elif char in "#&" and not text[line_start:i].strip():
            end = text.find("\n", i)
            i = length if end < 0 else end
        elif match := _IDENT.match(text, i):
            tokens.append(Token("id", match.group(0), line, i - line_start + 1))
            i = match.end()
        elif match := _NUMBER.match(text, i):
            i = match.end()
        else:
            tokens.append(Token("punct", char, line, i - line_start + 1))
            i += 1
    return tokens


@dataclass
class ModuleScan:
    # (имя как в коде, строка, колонка)
    calls: list[tuple[str, int, int]] = field(default_factory=list)
    news: list[tuple[str, int, int]] = field(default_factory=list)
    defined: set[str] = field(default_factory=set)


def scan(text: str) -> ModuleScan:
    tokens = lex(text)
    result = ModuleScan()
    for index, token in enumerate(tokens):
        if token.kind != "id":
            continue
        name = normalize(token.value)
        previous = tokens[index - 1] if index else None
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        previous_word = normalize(previous.value) if previous and previous.kind == "id" else ""
        if previous_word in _DEFINE:
            result.defined.add(name)
        elif previous_word in _NEW:
            result.news.append((token.value, token.line, token.column))
        elif name in KEYWORDS:
            continue
        elif (
            following is not None
            and following.value == "("
            and not (previous is not None and previous.value in (".", "~"))
        ):
            result.calls.append((token.value, token.line, token.column))
    return result


def exported_names(text: str) -> set[str]:
    return {normalize(name) for name in _EXPORTED.findall(text)}


def global_module_exports(project_dir: Path) -> set[str]:
    """Экспортные методы глобальных общих модулей выгрузки: их вызывают без имени модуля."""
    names: set[str] = set()
    modules = project_dir / "CommonModules"
    if not modules.is_dir():
        return names
    for description in modules.glob("*.xml"):
        try:
            if not _GLOBAL_FLAG.search(description.read_text("utf-8-sig", errors="replace")):
                continue
            module = modules / description.stem / "Ext" / "Module.bsl"
            if module.is_file():
                names |= exported_names(module.read_text("utf-8-sig", errors="replace"))
        except OSError:
            continue
    return names


class HelpLookup(Protocol):
    async def classify(self, names: Iterable[str]) -> dict[str, str]: ...

    async def version(self) -> str: ...


@dataclass(frozen=True)
class PlatformIssue:
    label: str
    line: int
    column: int
    message: str


@dataclass(frozen=True)
class PlatformReport:
    issues: tuple[PlatformIssue, ...] = ()
    version: str = "?"
    # Почему проверка не сделана или сделана не целиком
    note: str = ""
    skipped: bool = False


async def check_platform(
    sources: list[tuple[str, str]],
    lookup: HelpLookup,
    *,
    known: set[str] | None = None,
    project_used: bool = False,
) -> PlatformReport:
    """sources — пары (метка файла для ответа, текст модуля)."""
    known = known or set()
    scans = [(label, scan(text)) for label, text in sources]
    wanted: set[str] = set()
    for _, module in scans:
        wanted |= {normalize(n) for n, _, _ in module.news}
        wanted |= {
            normalize(n)
            for n, _, _ in module.calls
            if normalize(n) not in module.defined and normalize(n) not in known
        }
    note = ""
    if len(wanted) > MAX_NAMES:
        note = f"Проверено {MAX_NAMES} имён из {len(wanted)}: сузьте проверку до файла."
        wanted = set(sorted(wanted)[:MAX_NAMES])

    classes = await lookup.classify(wanted)
    version = await lookup.version()
    where = "ни в справке платформы, ни в модуле"
    if project_used:
        where += ", ни в глобальных общих модулях"
    issues: list[PlatformIssue] = []
    for label, module in scans:
        for name, line, column in module.news:
            if normalize(name) in wanted and classes.get(normalize(name)) != "type":
                message = f"Новый {name}: такого типа нет в справке платформы"
                issues.append(PlatformIssue(label, line, column, message))
        for name, line, column in module.calls:
            low = normalize(name)
            if low in wanted and low not in module.defined and not classes.get(low):
                issues.append(PlatformIssue(label, line, column, f"{name}(): нет {where}"))
    issues.sort(key=lambda i: (i.label, i.line, i.column))
    return PlatformReport(issues=tuple(issues), version=version, note=note)


async def gather_limited(coroutines: list, limit: int = 16) -> list:
    """asyncio.gather не более чем по limit задач за раз."""
    results: list = []
    for start in range(0, len(coroutines), limit):
        results += await asyncio.gather(*coroutines[start : start + limit])
    return results
