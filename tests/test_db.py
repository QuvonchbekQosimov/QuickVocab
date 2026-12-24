"""Tests for SQLite WAL CacheDB (LRU eviction) and VocabDB (CRUD, dedup, BOM CSV)."""

import csv
from pathlib import Path

from app.db import CacheDB, VocabDB


def test_cache_db_wal_hit_miss_and_lru_eviction(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db", max_entries=3)
    try:
        assert cache.journal_mode() == "wal"
        assert cache.get("missing", "auto_uz") is None

        cache.put("one", "auto_uz", "bir")
        cache.put("two", "auto_uz", "ikki")
        cache.put("three", "auto_uz", "uch")
        assert cache.count() == 3

        # Touch "one" so "two" becomes the oldest
        hit = cache.get("ONE", "auto_uz")
        assert hit is not None
        assert hit.translation == "bir"

        # Insert "four" -> evicts "two"
        cache.put("four", "auto_uz", "to'rt")
        assert cache.count() == 3
        assert cache.get("two", "auto_uz") is None
        assert cache.get("one", "auto_uz") is not None
        assert cache.get("three", "auto_uz") is not None
        assert cache.get("four", "auto_uz") is not None

        cache.clear()
        assert cache.count() == 0
    finally:
        cache.close()


def test_vocab_db_crud_duplicate_protection_and_anki_bom_csv(tmp_path: Path):
    db = VocabDB(tmp_path / "vocab.db")
    try:
        assert db.journal_mode() == "wal"

        created, entry1 = db.add_entry(
            "Hello", "Salom", ipa="/həˈloʊ/", example="Hello, world!"
        )
        assert created is True
        assert entry1 is not None

        # Case-insensitive normalized duplicate should be prevented
        created2, entry2 = db.add_entry("  hello  ", "Salom (dup)")
        assert created2 is False
        assert entry2 is not None and entry2.id == entry1.id
        assert db.count() == 1
        assert db.exists("HELLO") is True

        db.add_entry("Book", "Kitob O‘zbekcha", example="Read a book.")
        assert db.count() == 2

        # Search
        results = db.list_entries("kitob")
        assert len(results) == 1
        assert results[0].source_text == "Book"

        # Export Anki CSV with UTF-8 BOM
        csv_path = tmp_path / "anki.csv"
        exported = db.export_anki_csv(csv_path)
        assert exported == 2
        raw_bytes = csv_path.read_bytes()
        assert raw_bytes.startswith(b"\xef\xbb\xbf")

        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[0] == ["Word", "Translation", "IPA", "Example"]
        assert any("Kitob O‘zbekcha" in r for r in rows[1:])

        # Delete
        assert db.delete_by_source("hello") is True
        assert db.count() == 1
        assert db.delete_entry(entry1.id) is False
    finally:
        db.close()
