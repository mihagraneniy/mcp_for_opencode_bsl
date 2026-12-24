"""Чтение файлов справки платформы 1С (*.hbk).

Файл .hbk — контейнер 1С. Внутри:
- Book — заголовок книги в скобочном формате 1С;
- PackBlock — zip, в нём дерево разделов (тоже скобочный формат);
- FileStorage — zip со страницами справки в HTML.

Контейнер устроен так: 16 байт заголовка, затем блоки. Каждый блок начинается с
31-байтового текстового заголовка «\\r\\n<размер данных> <размер страницы> <следующая
страница> \\r\\n» (числа — 8 шестнадцатеричных цифр), длинные данные идут цепочкой
страниц. Первый блок — оглавление: тройки int32 (адрес заголовка файла, адрес данных,
0x7fffffff). В заголовке файла после 20 байт дат лежит имя в UTF-16LE.
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

END = 0x7FFFFFFF
BLOCK_HEADER = 31
_TOKEN_END = re.compile(r"[,{}\s]")


class HbkError(Exception):
    """Файл справки повреждён или имеет неизвестный формат."""


def _read_block(data: bytes, offset: int) -> bytes:
    parts: list[bytes] = []
    total: int | None = None
    seen: set[int] = set()
    while offset != END:
        if offset in seen or offset < 0 or offset + BLOCK_HEADER > len(data):
            raise HbkError(f"битый адрес блока: {offset}")
        seen.add(offset)
        header = data[offset : offset + BLOCK_HEADER]
        if header[:2] != b"\r\n":
            raise HbkError(f"нет заголовка блока по адресу {offset}")
        try:
            size = int(header[2:10], 16)
            page = int(header[11:19], 16)
            next_offset = int(header[20:28], 16)
        except ValueError as error:
            raise HbkError(f"битый заголовок блока по адресу {offset}") from error
        if total is None:
            total = size
        start = offset + BLOCK_HEADER
        parts.append(data[start : start + page])
        offset = next_offset
    return b"".join(parts)[: total or 0]


def read_container(data: bytes) -> dict[str, bytes]:
    """Вложенные файлы контейнера: имя → содержимое."""
    if len(data) < 16 + BLOCK_HEADER:
        raise HbkError("файл слишком короткий для контейнера 1С")
    toc = _read_block(data, 16)
    files: dict[str, bytes] = {}
    for position in range(0, len(toc) - len(toc) % 12, 12):
        header_offset, data_offset, _ = struct.unpack_from("<iii", toc, position)
        header = _read_block(data, header_offset)
        name = header[20:].decode("utf-16-le", errors="replace").rstrip("\0")
        files[name] = _read_block(data, data_offset)
    return files


def parse_braces(text: str) -> list:
    """Скобочный формат 1С ({1,"строка",{...}}) → вложенные списки.

    Числа становятся int, строки в кавычках — str (удвоенная кавычка — экранирование),
    прочие значения (GUID и т. п.) — str. Возвращает первый список верхнего уровня.
    """
    text = text.lstrip("\ufeff")
    result: list = []
    stack: list[list] = []
    position, length = 0, len(text)
    while position < length:
        char = text[position]
        if char == "{":
            new: list = []
            (stack[-1] if stack else result).append(new)
            stack.append(new)
            position += 1
        elif char == "}":
            if not stack:
                raise HbkError("лишняя закрывающая скобка")
            stack.pop()
            position += 1
        elif char == "," or char.isspace():
            position += 1
        elif char == '"':
            chunks: list[str] = []
            position += 1
            while True:
                end = text.find('"', position)
                if end < 0:
                    raise HbkError("незакрытая строка")
                chunks.append(text[position:end])
                if end + 1 < length and text[end + 1] == '"':
                    chunks.append('"')
                    position = end + 2
                    continue
                position = end + 1
                break
            _append_value(stack, "".join(chunks))
        else:
            match = _TOKEN_END.search(text, position)
            end = match.start() if match else length
            token = text[position:end]
            _append_value(stack, int(token) if re.fullmatch(r"-?\d+", token) else token)
            position = end
    if stack:
        raise HbkError("незакрытая скобка")
    if not result:
        raise HbkError("нет данных в скобочном формате")
    return result[0]


def _append_value(stack: list[list], value: object) -> None:
    if not stack:
        raise HbkError("значение вне скобок")
    stack[-1].append(value)


@dataclass(frozen=True)
class TreeNode:
    id: int
    parent: int
    children: tuple[int, ...]
    # Язык → заголовок: {"ru": "ТаблицаЗначений", "en": "ValueTable"} или {"#": "..."}
    titles: dict[str, str]
    # Путь страницы внутри FileStorage, например /objects/.../ValueTable.html; "" у групп
    path: str

    @property
    def title_ru(self) -> str:
        return self.titles.get("ru") or self.titles.get("#") or ""

    @property
    def title_en(self) -> str:
        return self.titles.get("en", "")


def parse_tree(text: str) -> dict[int, TreeNode]:
    """Дерево разделов: {число, {id, родитель, число детей, дети..., {заголовки, путь}}, ...}."""
    root = parse_braces(text)
    nodes: dict[int, TreeNode] = {}
    for item in root[1:]:
        if not isinstance(item, list) or len(item) < 3:
            continue
        node_id, parent, count = item[0], item[1], item[2]
        if not all(isinstance(value, int) for value in (node_id, parent, count)):
            continue
        children = tuple(c for c in item[3 : 3 + count] if isinstance(c, int))
        info = item[3 + count] if len(item) > 3 + count else []
        titles, path = _node_info(info if isinstance(info, list) else [])
        nodes[node_id] = TreeNode(node_id, parent, children, titles, path)
    return nodes


def _node_info(info: list) -> tuple[dict[str, str], str]:
    # {1,1,{1,2,{"ru","Имя"},{"en","Name"}},"/путь"}
    titles: dict[str, str] = {}
    path = ""
    for part in info:
        if isinstance(part, str):
            path = part
        elif isinstance(part, list):
            for pair in part:
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and all(isinstance(value, str) for value in pair)
                ):
                    titles[pair[0]] = pair[1]
    return titles, path


@dataclass
class HelpBook:
    """Одна книга справки: дерево разделов и доступ к страницам."""

    name: str
    title: str
    nodes: dict[int, TreeNode]
    _pages: zipfile.ZipFile = field(repr=False)

    def page(self, path: str) -> str | None:
        """HTML страницы по пути из дерева или None, если страницы нет."""
        name = path.lstrip("/")
        if not name:
            return None
        try:
            raw = self._pages.read(name)
        except KeyError:
            return None
        return raw.decode("utf-8-sig", errors="replace")

    def ancestors(self, node: TreeNode):
        """Родители узла снизу вверх."""
        seen: set[int] = set()
        current = self.nodes.get(node.parent)
        while current is not None and current.id not in seen:
            seen.add(current.id)
            yield current
            current = self.nodes.get(current.parent)


def load_book(path: Path) -> HelpBook:
    """Прочитать файл .hbk целиком в память."""
    files = read_container(path.read_bytes())
    missing = {"Book", "PackBlock", "FileStorage"} - files.keys()
    if missing:
        raise HbkError(f"{path.name}: нет частей {', '.join(sorted(missing))}")
    try:
        meta = parse_braces(files["Book"].decode("utf-8-sig", errors="replace"))
        name = meta[1] if len(meta) > 1 and isinstance(meta[1], str) else path.stem
        title_info = meta[2] if len(meta) > 2 and isinstance(meta[2], list) else []
        titles, _ = _node_info([title_info])
        nodes: dict[int, TreeNode] = {}
        with zipfile.ZipFile(io.BytesIO(files["PackBlock"])) as tree_zip:
            for member in tree_zip.namelist():
                nodes.update(parse_tree(tree_zip.read(member).decode("utf-8-sig", "replace")))
        pages = zipfile.ZipFile(io.BytesIO(files["FileStorage"]))
    except zipfile.BadZipFile as error:
        raise HbkError(f"{path.name}: битый zip внутри справки") from error
    title = titles.get("ru") or titles.get("#") or name
    return HelpBook(name=name, title=title, nodes=nodes, _pages=pages)
