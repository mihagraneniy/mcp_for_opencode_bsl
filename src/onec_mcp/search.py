"""Поиск в Qdrant: BM25 на разреженных векторах и, если задан endpoint эмбеддингов, гибрид.

BM25 считаем сами: токены → хэши → веса TF с нормировкой по длине документа, а IDF
досчитывает Qdrant (modifier=IDF). Так не нужны модели и доступ в интернет.
"""

from __future__ import annotations

import logging
import re
import zlib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import httpx
import snowballstemmer
from qdrant_client import AsyncQdrantClient, models

log = logging.getLogger(__name__)

SPARSE = "bm25"
DENSE = "dense"
_K1 = 1.2
_B = 0.75
_BATCH = 256
_PREFIX = 5
_PREFIX_FROM = 6

_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё_]+")
# Части идентификатора в CamelCase: HTTPСоединение → HTTP, Соединение
_CAMEL = re.compile(
    r"[A-ZА-ЯЁ]+(?=[A-ZА-ЯЁ][a-zа-яё])|[A-ZА-ЯЁ]?[a-zа-яё]+|[A-ZА-ЯЁ]+|\d+"
)
_CYRILLIC = re.compile(r"[а-яё]")


class SearchError(Exception):
    """Индекс недоступен или не создан."""


def normalize(text: str) -> str:
    return text.strip().lower().replace("ё", "е")


@lru_cache(maxsize=1)
def _stemmers() -> tuple[Any, Any]:
    return snowballstemmer.stemmer("russian"), snowballstemmer.stemmer("english")


@lru_cache(maxsize=200_000)
def _stem(word: str) -> str:
    russian, english = _stemmers()
    stemmer = russian if _CYRILLIC.search(word) else english
    return stemmer.stemWord(word)


def tokenize(text: str) -> list[str]:
    """Токены для BM25: основы слов и частей CamelCase, «=имя» для целых идентификаторов
    и «~префикс» из 5 букв для длинных слов.

    Префикс страхует стеммер: Snowball сводит «этикетки» к «этикетк», а «этикеток»
    оставляет как есть, и без префикса такие формы не совпали бы.
    """
    tokens: list[str] = []
    for word in _WORD.findall(text):
        parts = [normalize(part) for part in _CAMEL.findall(word)]
        if len(parts) > 1:
            tokens.append("=" + normalize(word))
        elif not parts:
            parts = [normalize(word)]
        for part in parts:
            if len(part) > 1 or part.isdigit():
                tokens.append(_stem(part))
                if len(part) >= _PREFIX_FROM and not part.isdigit():
                    tokens.append("~" + part[:_PREFIX])
    return tokens


def _token_id(token: str) -> int:
    return zlib.crc32(token.encode("utf-8")) & 0x7FFFFFFF


def document_vector(tokens: Sequence[str], avg_length: float) -> models.SparseVector:
    counts = Counter(_token_id(token) for token in tokens)
    norm = _K1 * (1 - _B + _B * len(tokens) / max(avg_length, 1.0))
    indices = list(counts)
    values = [tf * (_K1 + 1) / (tf + norm) for tf in counts.values()]
    return models.SparseVector(indices=indices, values=values)


def query_vector(text: str) -> models.SparseVector:
    ids = sorted({_token_id(token) for token in tokenize(text)})
    return models.SparseVector(indices=ids, values=[1.0] * len(ids))


class Embedder:
    """Клиент OpenAI-совместимого endpoint /embeddings (LM Studio, vLLM, корпоративный)."""

    def __init__(
        self,
        url: str,
        model: str,
        api_key: str = "",
        *,
        query_prefix: str = "",
        document_prefix: str = "",
        batch_size: int = 32,
        timeout: float = 120.0,
    ) -> None:
        self.url = url.rstrip("/") + "/embeddings"
        self.model = model
        self.api_key = api_key
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self.batch_size = batch_size
        self.timeout = timeout

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        prefix = self.query_prefix if query else self.document_prefix
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for start in range(0, len(texts), self.batch_size):
                batch = [prefix + text for text in texts[start : start + self.batch_size]]
                response = await client.post(
                    self.url, json={"model": self.model, "input": batch}, headers=headers
                )
                response.raise_for_status()
                items = sorted(response.json()["data"], key=lambda item: item["index"])
                vectors.extend(item["embedding"] for item in items)
        return vectors


@dataclass(frozen=True)
class Document:
    id: str
    # Текст для BM25 (имена можно повторить, чтобы поднять их вес)
    text: str
    # Текст для смыслового поиска; пустой — документ без плотного вектора
    embed_text: str
    payload: dict[str, Any]


def _equals(field: str, value: str) -> models.Filter:
    condition = models.FieldCondition(key=field, match=models.MatchValue(value=value))
    return models.Filter(must=[condition])


def make_client(url: str) -> AsyncQdrantClient:
    if url == ":memory:":
        return AsyncQdrantClient(location=":memory:")
    return AsyncQdrantClient(url=url, timeout=60, check_compatibility=False)


class SearchIndex:
    """Одна коллекция Qdrant с BM25 и необязательным плотным вектором."""

    def __init__(
        self, client: AsyncQdrantClient, collection: str, embedder: Embedder | None = None
    ) -> None:
        self.client = client
        self.collection = collection
        self.embedder = embedder
        self._has_dense: bool | None = None
        # Коллекция уже была найдена: не спрашиваем Qdrant перед каждым запросом
        self._seen = False

    async def exists(self) -> bool:
        if self._seen:
            return True
        try:
            self._seen = await self.client.collection_exists(self.collection)
        except Exception as error:  # нет связи с Qdrant — понятная ошибка для модели
            raise SearchError(f"нет связи с Qdrant: {error}") from error
        return self._seen

    async def rebuild(self, documents: Sequence[Document], keyword_fields: Sequence[str]) -> int:
        """Пересоздать коллекцию и загрузить документы. Возвращает их число."""
        await self.drop()
        return await self.add_part(None, [documents], keyword_fields)

    async def drop(self) -> None:
        if await self.exists():
            await self.client.delete_collection(self.collection)
        self._seen = False
        self._has_dense = None

    async def add_part(
        self,
        part: tuple[str, str] | None,
        chunks: Iterable[Sequence[Document]],
        keyword_fields: Sequence[str],
    ) -> int:
        """Заменить часть коллекции (поле part[0] == part[1]) документами из chunks.

        Документы идут пачками, чтобы большая конфигурация не занимала всю память.
        Коллекция создаётся при первой пачке; плотный вектор — если задан endpoint эмбеддингов.
        """
        total = 0
        if part is not None and await self.exists():
            if await self._dense_configured() != (self.embedder is not None):
                raise SearchError(
                    "настройки эмбеддингов изменились после индексации: "
                    "переиндексируйте всё целиком"
                )
            field, value = part
            await self.client.delete(
                self.collection,
                points_selector=models.FilterSelector(filter=_equals(field, value)),
            )
        for chunk in chunks:
            for start in range(0, len(chunk), _BATCH):
                batch = chunk[start : start + _BATCH]
                dense = await self._embed(batch) if self.embedder is not None else None
                if not await self.exists():
                    await self._create(len(dense[0]) if dense else None, keyword_fields)
                token_lists = [tokenize(document.text) for document in batch]
                avg_length = sum(map(len, token_lists)) / max(len(token_lists), 1)
                points = []
                for number, document in enumerate(batch):
                    vector: dict[str, Any] = {
                        SPARSE: document_vector(token_lists[number], avg_length)
                    }
                    if dense:
                        vector[DENSE] = dense[number]
                    points.append(
                        models.PointStruct(id=document.id, vector=vector, payload=document.payload)
                    )
                await self.client.upsert(self.collection, points=points)
                total += len(batch)
        return total

    async def _create(self, dense_size: int | None, keyword_fields: Sequence[str]) -> None:
        vectors_config = (
            {DENSE: models.VectorParams(size=dense_size, distance=models.Distance.COSINE)}
            if dense_size
            else {}
        )
        await self.client.create_collection(
            self.collection,
            vectors_config=vectors_config,
            sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        for name in keyword_fields:
            await self.client.create_payload_index(
                self.collection, field_name=name, field_schema=models.PayloadSchemaType.KEYWORD
            )
        self._seen = True
        self._has_dense = bool(dense_size)

    async def count(self, field: str, value: str) -> int:
        if not await self.exists():
            return 0
        result = await self.client.count(
            self.collection, count_filter=_equals(field, value), exact=True
        )
        return result.count

    async def _embed(self, documents: Sequence[Document]) -> list[list[float]]:
        assert self.embedder is not None
        return await self.embedder.embed([d.embed_text or d.text for d in documents])

    async def _dense_configured(self) -> bool:
        if self._has_dense is None:
            info = await self.client.get_collection(self.collection)
            vectors = info.config.params.vectors
            self._has_dense = isinstance(vectors, dict) and DENSE in vectors
        return self._has_dense

    async def _dense_available(self) -> bool:
        return self.embedder is not None and await self._dense_configured()

    async def search(
        self, text: str, *, limit: int, where: models.Filter | None = None
    ) -> list[dict[str, Any]]:
        if not await self.exists():
            raise SearchError("индекс не создан")
        sparse = query_vector(text)
        dense: list[float] | None = None
        if self.embedder is not None and await self._dense_available():
            try:
                dense = (await self.embedder.embed([text], query=True))[0]
            except Exception as error:  # endpoint недоступен — ищем только по BM25
                log.warning("эмбеддинги недоступны, поиск только по словам: %s", error)
        if dense is not None:
            response = await self.client.query_points(
                self.collection,
                prefetch=[
                    models.Prefetch(query=sparse, using=SPARSE, filter=where, limit=limit * 4),
                    models.Prefetch(query=dense, using=DENSE, filter=where, limit=limit * 4),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                limit=limit,
                with_payload=True,
            )
        elif sparse.indices:
            response = await self.client.query_points(
                self.collection,
                query=sparse,
                using=SPARSE,
                query_filter=where,
                limit=limit,
                with_payload=True,
            )
            # Документы без общих слов с запросом не нужны
            return [p.payload or {} for p in response.points if p.score and p.score > 0]
        else:
            return []
        return [point.payload or {} for point in response.points]

    async def find(
        self,
        field: str,
        value: str,
        *,
        limit: int = 20,
        fields: list[str] | None = None,
        also: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Точный поиск по ключевому полю (в том числе по элементу списка); also —
        дополнительные условия «поле = значение»."""
        if not await self.exists():
            raise SearchError("индекс не создан")
        conditions = [(field, value), *(also or {}).items()]
        points, _ = await self.client.scroll(
            self.collection,
            scroll_filter=models.Filter(
                must=[
                    models.FieldCondition(key=key, match=models.MatchValue(value=item))
                    for key, item in conditions
                ]
            ),
            limit=limit,
            with_payload=fields if fields is not None else True,
        )
        return [point.payload or {} for point in points]

    async def sample(self) -> dict[str, Any] | None:
        if not await self.exists():
            raise SearchError("индекс не создан")
        points, _ = await self.client.scroll(
            self.collection, limit=1, with_payload=["version"]
        )
        return points[0].payload if points else None
