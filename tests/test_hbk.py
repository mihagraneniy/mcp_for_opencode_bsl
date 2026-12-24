from __future__ import annotations

from pathlib import Path

import pytest
from help_fixture import SHCNTX_TREE, build_container, write_help_dir

from onec_mcp.hbk import HbkError, load_book, parse_braces, parse_tree, read_container


def test_container_roundtrip_with_page_chains() -> None:
    files = {"Book": b"x" * 10, "Long": bytes(range(256)) * 9, "Empty": b""}
    data = build_container(files, page=100)
    assert read_container(data) == files


def test_container_rejects_garbage() -> None:
    with pytest.raises(HbkError):
        read_container(b"not a container")
    with pytest.raises(HbkError):
        read_container(b"\0" * 16 + b"x" * 64)


def test_parse_braces() -> None:
    text = '\ufeff{7,"Имя ""в кавычках""",\n{1,{"ru","Да"}},-3,abc-12}'
    assert parse_braces(text) == [7, 'Имя "в кавычках"', [1, ["ru", "Да"]], -3, "abc-12"]


@pytest.mark.parametrize("text", ["{1,2", "1}", '{"незакрытая}', ""])
def test_parse_braces_errors(text: str) -> None:
    with pytest.raises(HbkError):
        parse_braces(text)


def test_parse_tree() -> None:
    nodes = parse_tree(SHCNTX_TREE)
    assert len(nodes) == 11
    table = nodes[6]
    assert (table.parent, table.children) == (5, (7, 9))
    assert (table.title_ru, table.title_en) == ("ТаблицаЗначений", "ValueTable")
    assert table.path == "/objects/catalog20/ValueTable.html"
    assert nodes[1].title_ru == "Глобальный контекст" and nodes[1].title_en == ""
    assert nodes[2].path == ""


def test_load_book(tmp_path: Path) -> None:
    help_dir = write_help_dir(tmp_path / "bin")
    book = load_book(help_dir / "shcntx_ru.hbk")
    assert book.name == "SyntaxHelperContext"
    assert book.title == "Справка"
    html = book.page("/objects/catalog20/ValueTable/methods/Find600.html")
    assert html is not None and "ValueTable.Find" in html
    assert book.page("/objects/missing.html") is None
    assert [n.id for n in book.ancestors(book.nodes[8])] == [7, 6, 5]


def test_load_book_bad_file(tmp_path: Path) -> None:
    path = tmp_path / "bad_ru.hbk"
    path.write_bytes(build_container({"Book": b"{1}"}))
    with pytest.raises(HbkError, match="нет частей"):
        load_book(path)
