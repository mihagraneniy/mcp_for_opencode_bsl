from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from pathlib import Path

import pytest
from help_fixture import write_help_dir
from qdrant_client import AsyncQdrantClient

from onec_mcp.config import Settings
from onec_mcp.hbk import load_book
from onec_mcp.help import HelpError, HelpService, iter_entries, platform_version

pytestmark = pytest.mark.anyio


class FakeEmbedder:
    """Детерминированные «эмбеддинги» по хэшу слов, чтобы проверить гибридный путь."""

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts, *, query: bool = False) -> list[list[float]]:
        self.calls += 1
        vectors = []
        for text in texts:
            vector = [0.0] * 16
            for word in text.lower().split():
                vector[hashlib.md5(word.encode()).digest()[0] % 16] += 1.0
            vectors.append(vector)
        return vectors


def test_entries(tmp_path: Path) -> None:
    help_dir = write_help_dir(tmp_path / "bin")
    entries = {e.path: e for e in iter_entries(load_book(help_dir / "shcntx_ru.hbk"), "shcntx")}
    assert "/objects/missing.html" not in entries

    find = entries["/objects/catalog20/ValueTable/methods/Find600.html"]
    assert find.kind == "method"
    assert (find.owner_ru, find.owner_en) == ("ТаблицаЗначений", "ValueTable")
    assert set(find.keys) == {
        "таблицазначений.найти",
        "таблицазначений.find",
        "valuetable.найти",
        "valuetable.find",
    }
    assert find.summary == "Ищет значение в колонках строк таблицы."
    assert find.availability == "Сервер, толстый клиент."

    message = entries["/objects/Global context/methods/catalog10/Message100.html"]
    assert message.kind == "method" and message.global_member
    assert "сообщить" in message.keys and "message" in message.keys

    assert entries["/objects/catalog20/ValueTable.html"].kind == "type"
    assert entries["/objects/catalog20.html"].kind == "category"
    assert entries["/objects/catalog20.html"].keys == []
    assert entries["/objects/catalog20/ValueTable/properties/Columns500.html"].kind == "property"


def test_platform_version(settings: Settings) -> None:
    assert platform_version(settings) == "8.5.0.1"
    host = "C:/Program Files/1cv8/8.5.1.1529/bin"
    assert platform_version(replace(settings, platform_version="", host_platform_dir=host)) == (
        "8.5.1.1529"
    )
    assert platform_version(replace(settings, platform_version="")) == "?"


@pytest.fixture
async def service(settings: Settings, tmp_path: Path) -> HelpService:
    help_dir = write_help_dir(tmp_path / "bin")
    service = HelpService(
        replace(settings, platform_help_dir=help_dir),
        client=AsyncQdrantClient(location=":memory:"),
    )
    report = await service.reindex()
    assert report.books == {"shcntx": 7, "shlang": 1}
    assert report.missing == ("shquery_ru.hbk",)
    assert "Справка платформы 8.5.0.1: записей 8." in report.text()
    return service


async def test_search(service: HelpService) -> None:
    text = await service.search("найти значение в таблице")
    first = text.splitlines()[1]
    assert first.startswith("1. ТаблицаЗначений.Найти (ValueTable.Find) — метод")
    assert 'help_get("ТаблицаЗначений", "Найти")' in text

    text = await service.search("Сообщить пользователю")
    assert "1. Сообщить (Message) — метод" in text
    assert 'help_get("Сообщить")' in text

    text = await service.search("коллекция", kind="property")
    assert "Колонки" in text and "Найти" not in text

    text = await service.search("обход коллекции цикл", kind="language")
    assert "Для Каждого Цикл — язык" in text


async def test_search_errors(service: HelpService) -> None:
    with pytest.raises(HelpError, match="пустой запрос"):
        await service.search("  ")
    with pytest.raises(HelpError, match="неизвестный kind"):
        await service.search("строка", kind="класс")
    assert "ничего не найдено" in await service.search("абракадабра")


async def test_get(service: HelpService) -> None:
    text = await service.get("ТаблицаЗначений", "Найти")
    assert text.startswith("ТаблицаЗначений.Найти (ValueTable.Find)")
    assert "Синтаксис:\nНайти(<Значение>, <Колонки>)" in text

    assert await service.get("valuetable.find") == text
    assert await service.get("ValueTable", "Find") == text
    assert (await service.get("Сообщить")).startswith("Глобальный контекст.Сообщить")
    assert (await service.get("ТаблицаЗначений")).startswith("ТаблицаЗначений (ValueTable)")


async def test_get_not_found_suggests(service: HelpService) -> None:
    text = await service.get("ТаблицаЗначений", "НайтиСтроку")
    assert text.startswith("«ТаблицаЗначений.НайтиСтроку» в справке не найдено. Похожие:")
    assert 'help_get("ТаблицаЗначений", "Найти")' in text


async def test_not_indexed(settings: Settings) -> None:
    service = HelpService(settings, client=AsyncQdrantClient(location=":memory:"))
    with pytest.raises(HelpError, match="reindex help"):
        await service.search("строка")
    with pytest.raises(HelpError, match="reindex help"):
        await service.get("Строка")


async def test_reindex_without_files(settings: Settings, tmp_path: Path) -> None:
    service = HelpService(
        replace(settings, platform_help_dir=tmp_path), client=AsyncQdrantClient(location=":memory:")
    )
    with pytest.raises(HelpError, match="нет файлов справки"):
        await service.reindex()


async def test_hybrid_search(settings: Settings, tmp_path: Path) -> None:
    embedder = FakeEmbedder()
    service = HelpService(
        replace(settings, platform_help_dir=write_help_dir(tmp_path / "bin")),
        client=AsyncQdrantClient(location=":memory:"),
        embedder=embedder,  # type: ignore[arg-type]
    )
    await service.reindex()
    calls = embedder.calls
    text = await service.search("найти значение в таблице")
    assert embedder.calls == calls + 1
    assert "ТаблицаЗначений.Найти" in text


@pytest.mark.qdrant
@pytest.mark.skipif(not os.environ.get("QDRANT_TEST_URL"), reason="нет QDRANT_TEST_URL")
async def test_real_qdrant(settings: Settings, tmp_path: Path) -> None:
    help_dir = write_help_dir(tmp_path / "bin")
    service = HelpService(
        replace(
            settings,
            qdrant_url=os.environ["QDRANT_TEST_URL"],
            help_collection="onec_help_test",
            platform_help_dir=help_dir,
        )
    )
    report = await service.reindex()
    assert report.total == 8
    text = await service.search("найти значение в таблице")
    assert text.splitlines()[1].startswith("1. ТаблицаЗначений.Найти")
    assert (await service.get("ValueTable", "Find")).startswith("ТаблицаЗначений.Найти")
    # Повторная индексация пересоздаёт коллекцию без дублей
    assert (await service.reindex()).total == 8
    assert len((await service.search("таблица")).splitlines()) > 1
