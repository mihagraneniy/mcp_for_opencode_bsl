"""Места вызова процедур и функций в модуле BSL — для инструмента find_callers.

Вызов — «Имя(» в коде без комментариев и строк (лексер из platform_check). Объявления
«Процедура Имя(» и «Новый Имя(» вызовами не считаются. Вызовы по строке
(ВыполнитьМетодКонфигурации("Модуль.Метод"), Вычислить) и подписки на события в
метаданных не видны.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterator
from dataclasses import dataclass

from .bsl_modules import Method
from .platform_check import Token, lex

_NOT_CALLS = {"процедура", "функция", "procedure", "function", "новый", "new"}
# Квалификатор-выражение: «Получить().Имя(», «Массив[0].Имя(»
EXPRESSION = "?"
MAX_LINE_TEXT = 160


@dataclass(frozen=True)
class Call:
    name: str  # как в коде
    qualifier: str  # имя перед точкой в нижнем регистре; "" — без точки; "?" — выражение
    line: int
    column: int
    # Вся цепочка имён перед методом: «справочники.товары» для Справочники.Товары.Метод(;
    # "" — без точки; "?" — выражение
    owner: str = ""


def _owner(tokens: list[Token], dot: int) -> str:
    """Цепочка «имя.имя» перед точкой с индексом dot; EXPRESSION, если в ней выражение."""
    parts: list[str] = []
    index = dot - 1
    while index >= 0 and tokens[index].kind == "id":
        parts.append(tokens[index].value.lower())
        if index >= 1 and tokens[index - 1].value == ".":
            index -= 2
            continue
        return ".".join(reversed(parts))
    return EXPRESSION


def iter_calls(tokens: list[Token]) -> Iterator[Call]:
    for index, token in enumerate(tokens):
        if token.kind != "id" or index + 1 >= len(tokens) or tokens[index + 1].value != "(":
            continue
        previous = tokens[index - 1] if index > 0 else None
        if previous is not None and previous.kind == "id" and previous.value.lower() in _NOT_CALLS:
            continue
        qualifier = owner = ""
        if previous is not None and previous.value == ".":
            owner = _owner(tokens, index - 1)
            qualifier = owner.rsplit(".", 1)[-1]
        yield Call(token.value, qualifier, token.line, token.column, owner)


def find_calls(text: str, names: set[str] | None = None) -> list[Call]:
    """Вызовы в тексте модуля; names — только эти имена (в нижнем регистре)."""
    calls = iter_calls(lex(text))
    if names is None:
        return list(calls)
    return [call for call in calls if call.name.lower() in names]


class MethodLocator:
    """Какая процедура модуля содержит строку."""

    def __init__(self, methods: list[Method]) -> None:
        self._methods = sorted(methods, key=lambda method: method.line)
        self._starts = [method.line for method in self._methods]

    def at(self, line: int) -> str:
        index = bisect.bisect_right(self._starts, line) - 1
        if index >= 0 and line <= self._methods[index].end_line:
            return self._methods[index].name
        return ""


def line_text(lines: list[str], line: int) -> str:
    text = lines[line - 1].strip() if 0 < line <= len(lines) else ""
    return text if len(text) <= MAX_LINE_TEXT else text[: MAX_LINE_TEXT - 1] + "…"
