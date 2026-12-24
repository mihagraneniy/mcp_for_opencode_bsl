from __future__ import annotations

from onec_mcp.search import document_vector, normalize, query_vector, tokenize


def test_tokenize_splits_camel_case_and_keeps_whole_name() -> None:
    tokens = tokenize("ТаблицаЗначений")
    assert tokens == ["=таблицазначений", "таблиц", "~табли", "значен", "~значе"]
    # Формы слова сводятся к одной основе
    assert tokenize("таблицы значений") == tokens[1:]


def test_tokenize_prefix_covers_stemmer_gaps() -> None:
    # Snowball даёт разные основы, общий префикс их связывает
    assert "~этике" in tokenize("этикетки") and "~этике" in tokenize("этикеток")
    assert not any(t.startswith("~") for t in tokenize("НДС сумма"))


def test_tokenize_mixed_scripts_and_abbreviations() -> None:
    tokens = tokenize("HTTPСоединение WSСсылки")
    assert "=httpсоединение" in tokens and "=wsссылки" in tokens
    assert "http" in tokens and "ws" in tokens


def test_tokenize_skips_one_letter_words() -> None:
    assert tokenize("а и в") == []
    assert tokenize("8 3") == ["8", "3"]


def test_vectors() -> None:
    tokens = tokenize("строка строка таблица")
    vector = document_vector(tokens, avg_length=3)
    assert len(vector.indices) == 4 == len(set(vector.indices))
    weights = dict(zip(vector.indices, vector.values, strict=True))
    assert max(weights.values()) > min(weights.values())
    query = query_vector("строки таблицы")
    assert sorted(query.indices) == sorted(vector.indices)
    assert set(query.values) == {1.0}


def test_normalize() -> None:
    assert normalize("  Ёлка.Найти ") == "елка.найти"
