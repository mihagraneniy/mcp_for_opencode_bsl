"""Синтетическая справка платформы: собирает файлы *.hbk в том же формате, что у 1С.

Тексты страниц придуманы для тестов; совпадает только структура.
"""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

END = 0x7FFFFFFF


def _block(payload: bytes, offset: int, page: int) -> bytes:
    """Блок контейнера: цепочка страниц по page байт с текстовыми заголовками."""
    pages = [payload[i : i + page] for i in range(0, len(payload), page)] or [b""]
    out = bytearray()
    for number, chunk in enumerate(pages):
        start = offset + len(out)
        next_offset = start + 31 + page if number + 1 < len(pages) else END
        size = len(payload) if number == 0 else 0
        out += f"\r\n{size:08x} {page:08x} {next_offset:08x} \r\n".encode("ascii")
        out += chunk.ljust(page, b"\0")
    return bytes(out)


def build_container(files: dict[str, bytes], page: int = 512) -> bytes:
    toc_size = 12 * len(files)
    offset = 16 + 31 + toc_size
    entries: list[tuple[int, int]] = []
    blocks: list[bytes] = []
    for name, data in files.items():
        header = b"\0" * 20 + name.encode("utf-16-le") + b"\0\0\0\0"
        header_block = _block(header, offset, len(header))
        header_offset = offset
        offset += len(header_block)
        data_block = _block(data, offset, page)
        entries.append((header_offset, offset))
        offset += len(data_block)
        blocks += [header_block, data_block]
    toc = b"".join(struct.pack("<iii", h, d, END) for h, d in entries)
    head = struct.pack("<iiii", END, page, 0, 0)
    return head + _block(toc, 16, toc_size) + b"".join(blocks)


def _zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, "\ufeff" + text)
    return buffer.getvalue()


def _node(node_id: int, parent: int, children: list[int], titles: dict[str, str], path: str) -> str:
    pairs = ",\n".join(f'{{"{lang}","{title}"}}' for lang, title in titles.items())
    kids = "".join(f"{child}," for child in children)
    return (
        f"{{{node_id},{parent},{len(children)},{kids}\n{{1,1,\n{{1,{len(titles)},\n{pairs}\n}}"
        f',"{path}"}}\n}}'
    )


def _tree(nodes: list[str]) -> str:
    return f"{{{len(nodes)},\n" + ",\n".join(nodes) + "\n}"


def _book(name: str, title: str) -> str:
    return f'{{7,"{name}",\n{{1,1,\n{{"#","{title}"}}\n}},1,"CONF_ENTERPRISE",\n{{1,0}},0}}'


def _page(title: str, body: str) -> str:
    return (
        '<html><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
        f'</head><body><h1 class="V8SH_pagetitle">{title}</h1>{body}</body></html>'
    )


FIND_PAGE = _page(
    "ТаблицаЗначений.Найти (ValueTable.Find)",
    '<p class="V8SH_title">ТаблицаЗначений (ValueTable)</p>'
    '<p class="V8SH_heading">Найти (Find)</p>'
    '<p class="V8SH_chapter">Синтаксис:</p>Найти(&lt;Значение&gt;, &lt;Колонки&gt;)'
    '<p class="V8SH_chapter">Параметры:</p>'
    '<div class="V8SH_rubric"> <p>&lt;Значение&gt; (обязательный)</div>Тип: Произвольный.<br>'
    "Что ищем.<br>"
    '<p class="V8SH_chapter">Описание:</p><p>Ищет значение в колонках строк таблицы.</p>'
    '<p class="V8SH_chapter">Доступность:</p><p>Сервер, толстый клиент.</p>'
    '<p class="V8SH_chapter">Пример:</p><p class="V8SH_codesample">'
    "Если&nbsp;Истина&nbsp;Тогда<BR>&nbsp;&nbsp;&nbsp;&nbsp;Стр&nbsp;=&nbsp;Т.Найти(1);<BR>"
    "КонецЕсли;</p>",
)

SHCNTX_PAGES = {
    "objects/Global context.html": _page(
        "Глобальный контекст", "<p>Свойства и методы, доступные без имени объекта.</p>"
    ),
    "objects/Global context/methods/catalog10.html": _page(
        "Работа с сообщениями", "<p>Методы для вывода сообщений.</p>"
    ),
    "objects/Global context/methods/catalog10/Message100.html": _page(
        "Глобальный контекст.Сообщить (Global context.Message)",
        '<p class="V8SH_chapter">Синтаксис:</p>Сообщить(&lt;ТекстСообщения&gt;)'
        '<p class="V8SH_chapter">Описание:</p><p>Показывает текст пользователю.</p>'
        '<p class="V8SH_chapter">Доступность:</p><p>Тонкий клиент, сервер.</p>',
    ),
    "objects/catalog20.html": _page("Универсальные коллекции", "<p>Коллекции значений.</p>"),
    "objects/catalog20/ValueTable.html": _page(
        "ТаблицаЗначений (ValueTable)",
        '<p class="V8SH_chapter">Методы:</p><p>Найти (Find)</p>'
        '<p class="V8SH_chapter">Описание:</p><p>Набор строк с одинаковыми колонками.</p>'
        '<p class="V8SH_chapter">Доступность:</p><p>Сервер, толстый клиент.</p>',
    ),
    "objects/catalog20/ValueTable/methods/Find600.html": FIND_PAGE,
    "objects/catalog20/ValueTable/properties/Columns500.html": _page(
        "ТаблицаЗначений.Колонки (ValueTable.Columns)",
        '<p class="V8SH_chapter">Описание:</p><p>Коллекция колонок таблицы.</p>',
    ),
}

SHCNTX_TREE = _tree(
    [
        _node(1, 0, [2], {"#": "Глобальный контекст"}, "/objects/Global context.html"),
        _node(2, 1, [3], {"#": "Методы"}, ""),
        _node(
            3, 2, [4], {"#": "Работа с сообщениями"},
            "/objects/Global context/methods/catalog10.html",
        ),
        _node(
            4, 3, [], {"ru": "Сообщить", "en": "Message"},
            "/objects/Global context/methods/catalog10/Message100.html",
        ),
        _node(5, 0, [6], {"#": "Универсальные коллекции"}, "/objects/catalog20.html"),
        _node(6, 5, [7, 9], {"ru": "ТаблицаЗначений", "en": "ValueTable"},
              "/objects/catalog20/ValueTable.html"),
        _node(7, 6, [8], {"#": "Методы"}, ""),
        _node(8, 7, [], {"ru": "Найти", "en": "Find"},
              "/objects/catalog20/ValueTable/methods/Find600.html"),
        _node(9, 6, [10], {"#": "Свойства"}, ""),
        _node(10, 9, [], {"ru": "Колонки", "en": "Columns"},
              "/objects/catalog20/ValueTable/properties/Columns500.html"),
        # Страницы нет в архиве — запись должна пропускаться
        _node(11, 0, [], {"#": "Пропавшая"}, "/objects/missing.html"),
    ]
)

SHLANG_PAGES = {
    "struct_ForEach": _page(
        "Для Каждого Цикл",
        '<p class="V8SH_chapter">Синтаксис:</p>'
        "Для Каждого &lt;Элемент&gt; Из &lt;Коллекция&gt; Цикл"
        '<p class="V8SH_chapter">Описание:</p><p>Обходит элементы коллекции по одному.</p>',
    ),
}

SHLANG_TREE = _tree(
    [
        _node(1, 0, [2], {"#": "Операторы"}, ""),
        _node(2, 1, [], {"#": "Для Каждого Цикл"}, "/struct_ForEach"),
    ]
)


def build_hbk(book: str, title: str, tree: str, pages: dict[str, str], page: int = 512) -> bytes:
    return build_container(
        {
            "Book": ("\ufeff" + _book(book, title)).encode("utf-8"),
            "FileStorage": _zip(pages),
            "PackBlock": _zip({"0": tree}),
        },
        page=page,
    )


def write_help_dir(directory: Path) -> Path:
    """Папка «bin» с двумя книгами справки; shquery нет — индекс должен это пережить."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "shcntx_ru.hbk").write_bytes(
        # Маленькие страницы, чтобы проверить чтение цепочек блоков
        build_hbk("SyntaxHelperContext", "Справка", SHCNTX_TREE, SHCNTX_PAGES, page=200)
    )
    (directory / "shlang_ru.hbk").write_bytes(
        build_hbk("SyntaxHelperLanguage", "Язык", SHLANG_TREE, SHLANG_PAGES)
    )
    return directory
