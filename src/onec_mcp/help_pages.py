"""Страница справки 1С: HTML → заголовок и разделы обычным текстом."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "table", "ul", "ol"}
_SKIP_CLASSES = {"V8SH_title", "V8SH_heading"}
_DROP_SECTIONS = {"Методическая информация"}
_SPACES = re.compile(r"[ \t\r\n\f\v]+")


@dataclass(frozen=True)
class HelpPage:
    title: str
    # Разделы в порядке страницы; у вступления имя ""
    sections: tuple[tuple[str, str], ...]

    def section(self, name: str) -> str:
        for title, text in self.sections:
            if title == name:
                return text
        return ""

    def render(self, limit: int) -> str:
        parts = [self.title] if self.title else []
        for name, text in self.sections:
            if name in _DROP_SECTIONS or not (name or text):
                continue
            parts.append(f"{name}:\n{text}" if name else text)
        result = "\n\n".join(part for part in parts if part.strip())
        if len(result) > limit:
            result = result[:limit].rstrip() + "\n… (страница обрезана)"
        return result


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.sections: list[tuple[str, list[str]]] = [("", [])]
        self._in_title = False
        self._chapter_tag: str | None = None
        self._chapter: list[str] = []
        self._skip_tag: str | None = None
        self._skip_depth = 0
        self._ignore = 0

    def _out(self, text: str) -> None:
        self.sections[-1][1].append(text)

    def _close_chapter(self) -> None:
        if self._chapter_tag is None:
            return
        name = _clean_line("".join(self._chapter)).rstrip(":").strip()
        self.sections.append((name, []))
        self._chapter_tag = None
        self._chapter = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if tag in ("script", "style"):
            self._ignore += 1
            return
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        if classes & _SKIP_CLASSES:
            self._skip_tag, self._skip_depth = tag, 1
            return
        if self._chapter_tag is not None and tag in _BLOCK_TAGS:
            self._close_chapter()
        if tag == "h1":
            self._in_title = True
            return
        if "V8SH_chapter" in classes:
            self._chapter_tag = tag
            return
        if tag in _BLOCK_TAGS:
            self._out("\n")
        if tag == "li":
            self._out("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._ignore = max(0, self._ignore - 1)
            return
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth == 0:
                    self._skip_tag = None
            return
        if tag == "h1":
            self._in_title = False
            return
        if self._chapter_tag == tag:
            self._close_chapter()
            return
        if tag in _BLOCK_TAGS:
            self._out("\n")

    def handle_data(self, data: str) -> None:
        if self._ignore or self._skip_tag is not None:
            return
        # Переводы строк из исходника HTML — просто пробелы; &nbsp; сохраняем до конца,
        # чтобы не потерять отступы в примерах кода
        data = _SPACES.sub(" ", data)
        if self._in_title:
            self.title.append(data)
        elif self._chapter_tag is not None:
            self._chapter.append(data)
        else:
            self._out(data)


def _clean_line(text: str) -> str:
    return _SPACES.sub(" ", text.replace("\xa0", " ")).strip()


def _clean_block(text: str) -> str:
    lines: list[str] = []
    for raw in text.split("\n"):
        line = _SPACES.sub(" ", raw).strip(" ").replace("\xa0", " ").rstrip()
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip("\n")


def parse_page(html: str) -> HelpPage:
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    parser._close_chapter()
    sections = tuple(
        (name, _clean_block("".join(chunks))) for name, chunks in parser.sections
    )
    sections = tuple((name, text) for name, text in sections if name or text)
    return HelpPage(title=_clean_line("".join(parser.title)), sections=sections)


def first_sentence(text: str, limit: int = 200) -> str:
    """Короткое описание для списка результатов: первая строка, не длиннее limit."""
    line = _clean_line(text.split("\n", 1)[0]) if text else ""
    if len(line) > limit:
        line = line[: limit - 1].rstrip() + "…"
    return line
