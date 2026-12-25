"""Проверка формы транзакций в коде BSL.

Правила и эталонная форма взяты из github.com/Vladimirov-Maxim/bsl-ls-mcp (MIT,
domain/checks/code_rules.py), реализация своя — на лексере из platform_check:

    НачатьТранзакцию();
    Попытка
        <блокировка, чтение, запись>
        ЗафиксироватьТранзакцию();       // последним оператором
    Исключение
        ОтменитьТранзакцию();            // первым оператором
        ЗаписьЖурналаРегистрации(...);
        ВызватьИсключение;
    КонецПопытки;

Ни BSL LS, ни проверка по справке такие ошибки не видят, а модели их делают часто.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from .bsl_modules import parse_methods
from .platform_check import Token, lex

_BEGIN = {"начатьтранзакцию", "begintransaction"}
_COMMIT = {"зафиксироватьтранзакцию", "committransaction"}
_ROLLBACK = {"отменитьтранзакцию", "rollbacktransaction"}
_RERAISE = {"вызватьисключение", "raise"}
_LOG = {"записьжурналарегистрации", "writelogevent"}
_LOCK = {"заблокировать", "lock"}
_READ = {"выполнить", "прочитать", "execute", "read"}
_DIALOGS = {
    "вопрос",
    "показатьвопрос",
    "предупреждение",
    "показатьпредупреждение",
    "открытьформумодально",
    "doquerybox",
    "showquerybox",
    "domessagebox",
    "showmessagebox",
    "openformmodal",
}
# Обработчики записи объекта: платформа уже открыла в них транзакцию
_WRITE_HANDLERS = {
    "передзаписью",
    "призаписи",
    "передудалением",
    "обработкапроведения",
    "обработкаудаленияпроведения",
    "beforewrite",
    "onwrite",
    "beforedelete",
    "posting",
    "undoposting",
}
_TRY, _EXCEPT, _END_TRY = {"попытка", "try"}, {"исключение", "except"}, {"конецпопытки", "endtry"}
_OBJECT_MODULE = re.compile(r"(ObjectModule|RecordSetModule)\.bsl$", re.IGNORECASE)
_QUICK = re.compile(r"НачатьТранзакцию|BeginTransaction", re.IGNORECASE)

STANDARD = (
    "Эталон: НачатьТранзакцию → сразу Попытка (блокировка, чтение, запись, "
    "ЗафиксироватьТранзакцию последней) → Исключение (ОтменитьТранзакцию первой, "
    "ЗаписьЖурналаРегистрации, ВызватьИсключение)."
)


@dataclass(frozen=True)
class TxIssue:
    label: str
    line: int
    code: str
    message: str


@dataclass(frozen=True)
class _Try:
    start: int
    except_line: int  # 0 — блок без Исключение
    end: int


class _Line:
    """Токены одной строки без комментариев и строковых литералов."""

    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens

    def __bool__(self) -> bool:
        return bool(self.tokens)

    def _calls(self) -> list[tuple[str, bool]]:
        """(имя в нижнем регистре, вызов через точку) для каждого «Имя(»."""
        found = []
        for index, token in enumerate(self.tokens):
            if token.kind != "id":
                continue
            following = self.tokens[index + 1] if index + 1 < len(self.tokens) else None
            if following is None or following.value != "(":
                continue
            dotted = index > 0 and self.tokens[index - 1].value == "."
            found.append((token.value.lower(), dotted))
        return found

    def calls(self, names: set[str]) -> bool:
        """Глобальный вызов: «Имя(» без точки перед ним."""
        return any(name in names and not dotted for name, dotted in self._calls())

    def method_calls(self, names: set[str]) -> bool:
        """Вызов метода объекта: «.Имя(»."""
        return any(name in names and dotted for name, dotted in self._calls())

    def words(self) -> set[str]:
        return {t.value.lower() for t in self.tokens if t.kind == "id"}


def _tries(lines: dict[int, _Line], start: int, end: int) -> list[_Try]:
    blocks: list[_Try] = []
    stack: list[list[int]] = []  # [Попытка, Исключение]
    for number in range(start, end):
        for token in lines[number].tokens:
            if token.kind != "id":
                continue
            word = token.value.lower()
            if word in _TRY:
                stack.append([number, 0])
            elif word in _EXCEPT and stack:
                stack[-1][1] = number
            elif word in _END_TRY and stack:
                begin, middle = stack.pop()
                blocks.append(_Try(begin, middle, number))
    return sorted(blocks, key=lambda block: block.start)


def check_module(label: str, text: str, *, object_module: bool = False) -> list[TxIssue]:
    if not _QUICK.search(text):
        return []
    by_line: dict[int, list[Token]] = defaultdict(list)
    for token in lex(text):
        by_line[token.line].append(token)
    issues: list[TxIssue] = []

    def add(line: int, code: str, message: str) -> None:
        issues.append(TxIssue(label, line, code, message))

    for method in parse_methods(text, body_limit=0):
        lines = {n: _Line(by_line.get(n, [])) for n in range(method.line, method.end_line + 1)}
        body = range(method.line + 1, method.end_line)
        begins = [n for n in body if lines[n].calls(_BEGIN)]
        if not begins:
            continue
        tries = _tries(lines, method.line + 1, method.end_line)
        has_commit = any(lines[n].calls(_COMMIT) for n in body)
        for begin in begins:
            if object_module and method.name.lower() in _WRITE_HANDLERS:
                add(
                    begin,
                    "tx.in-write-handler",
                    f"НачатьТранзакцию в обработчике {method.name}: платформа уже открыла "
                    "транзакцию записи, своя не нужна",
                )
            if not has_commit:
                add(begin, "tx.no-commit", "НачатьТранзакцию без ЗафиксироватьТранзакцию в методе")
            block = next((t for t in tries if t.start > begin), None)
            if block is None or block.except_line == 0:
                add(begin, "tx.no-try", "после НачатьТранзакцию нет Попытка … Исключение")
                continue
            between = next((n for n in range(begin + 1, block.start) if lines[n]), None)
            if between is not None:
                if lines[between].method_calls(_LOCK):
                    add(
                        between,
                        "tx.lock-outside-try",
                        "блокировка до Попытка: перенесите её внутрь",
                    )
                else:
                    add(
                        between,
                        "tx.code-before-try",
                        "код между НачатьТранзакцию и Попытка: Попытка должна идти сразу",
                    )
            in_try = [n for n in range(block.start + 1, block.except_line) if lines[n]]
            in_except = [n for n in range(block.except_line + 1, block.end) if lines[n]]
            if in_try and not lines[in_try[-1]].calls(_COMMIT):
                add(
                    in_try[-1],
                    "tx.commit-not-last",
                    "последний оператор Попытка — не ЗафиксироватьТранзакцию",
                )
            rollback = next((n for n in in_except if lines[n].calls(_ROLLBACK)), None)
            if rollback is None:
                add(block.except_line, "tx.no-rollback", "в Исключение нет ОтменитьТранзакцию")
            else:
                if in_except[0] != rollback:
                    add(
                        in_except[0],
                        "tx.code-before-rollback",
                        "в Исключение до ОтменитьТранзакцию выполняется код",
                    )
                if not any(n >= rollback and lines[n].words() & _RERAISE for n in in_except):
                    add(
                        block.except_line,
                        "tx.no-reraise",
                        "после ОтменитьТранзакцию нет ВызватьИсключение: ошибка будет скрыта",
                    )
                if not any(lines[n].calls(_LOG) for n in in_except):
                    add(
                        block.except_line,
                        "tx.rollback-not-logged",
                        "откат не записывается в журнал регистрации (запись через свой "
                        "общий модуль, например Модуль.Метод(...), не распознаётся: если она "
                        "есть, замечание ложное)",
                    )
            first_read = next((n for n in in_try if lines[n].method_calls(_READ)), None)
            lock = next((n for n in in_try if lines[n].method_calls(_LOCK)), None)
            if first_read and lock and lock > first_read:
                add(
                    lock,
                    "tx.lock-after-read",
                    f"блокировка после чтения (строка {first_read}): блокируйте до чтения",
                )
            for n in in_try:
                if lines[n].calls(_DIALOGS):
                    add(n, "tx.dialog-inside", "диалог с пользователем внутри транзакции")
    return sorted(issues, key=lambda issue: (issue.line, issue.code))


def check_transactions(sources: list[tuple[str, str]]) -> list[TxIssue]:
    """sources — (подпись, текст); по подписи-пути узнаём модуль объекта."""
    issues: list[TxIssue] = []
    for label, text in sources:
        issues += check_module(label, text, object_module=bool(_OBJECT_MODULE.search(label)))
    return issues
