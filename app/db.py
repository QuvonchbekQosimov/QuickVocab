"""SQLite WAL-mode storage for LRU translation cache and personal vocabulary."""

from __future__ import annotations

import csv
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from app.settings import get_app_data_dir

SRS_INTERVALS = (1, 3, 7, 14, 30)


def next_srs_interval(current_days: int) -> int:
    """Advance SRS interval: 0 -> 1 -> 3 -> 7 -> 14 -> 30 (capped at 30)."""
    for step in SRS_INTERVALS:
        if current_days < step:
            return step
    return SRS_INTERVALS[-1]


_KEY_PUNCT = " \t\r\n\"'“”‘’«».,!?;:()[]{}<>…—–-•|/\\`~*_"


def _normalize_key(text: str) -> str:
    collapsed = " ".join((text or "").strip().lower().split())
    stripped = collapsed.strip(_KEY_PUNCT).strip()
    return stripped or collapsed


@dataclass
class CachedTranslation:
    source_text: str
    direction: str
    translation: str
    alternatives: List[str]
    transliteration: str
    detected_lang: str
    provider: str


@dataclass
class VocabEntry:
    id: int
    source_text: str
    translation: str
    ipa: str
    example: str
    direction: str
    created_at: float
    review_count: int = 0
    interval_days: int = 0
    next_review_at: Optional[str] = None


class CacheDB:
    """Thread-safe SQLite LRU translation cache (WAL mode, capped size)."""

    def __init__(self, path: Path | None = None, max_entries: int = 5000) -> None:
        self.path = Path(path) if path is not None else get_app_data_dir() / "cache.db"
        self.max_entries = max(1, int(max_entries))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translation TEXT NOT NULL,
                    alternatives TEXT NOT NULL DEFAULT '[]',
                    transliteration TEXT NOT NULL DEFAULT '',
                    detected_lang TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT 'Google',
                    last_used REAL NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (cache_key, direction)
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_cache_last_used ON translations(last_used)"
            )
            self._conn.commit()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def get(self, text: str, direction: str) -> Optional[CachedTranslation]:
        key = _normalize_key(text)
        if not key:
            return None
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT source_text, direction, translation, alternatives,
                       transliteration, detected_lang, provider
                FROM translations
                WHERE cache_key = ? AND direction = ?
                """,
                (key, direction),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                """
                UPDATE translations
                SET last_used = ?, hit_count = hit_count + 1
                WHERE cache_key = ? AND direction = ?
                """,
                (now, key, direction),
            )
            self._conn.commit()

        try:
            alts = json.loads(row["alternatives"])
            if not isinstance(alts, list):
                alts = []
        except Exception:
            alts = []

        return CachedTranslation(
            source_text=row["source_text"],
            direction=row["direction"],
            translation=row["translation"],
            alternatives=alts,
            transliteration=row["transliteration"],
            detected_lang=row["detected_lang"],
            provider=row["provider"],
        )

    def put(
        self,
        source_text: str,
        direction: str,
        translation: str,
        alternatives: List[str] | None = None,
        transliteration: str = "",
        detected_lang: str = "",
        provider: str = "Google",
    ) -> None:
        key = _normalize_key(source_text)
        if not key or not translation:
            return
        now = time.time()
        alts_json = json.dumps(alternatives or [], ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO translations (
                    cache_key, direction, source_text, translation,
                    alternatives, transliteration, detected_lang,
                    provider, last_used, hit_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(cache_key, direction) DO UPDATE SET
                    source_text = excluded.source_text,
                    translation = excluded.translation,
                    alternatives = excluded.alternatives,
                    transliteration = excluded.transliteration,
                    detected_lang = excluded.detected_lang,
                    provider = excluded.provider,
                    last_used = excluded.last_used,
                    hit_count = translations.hit_count + 1
                """,
                (
                    key,
                    direction,
                    source_text.strip(),
                    translation,
                    alts_json,
                    transliteration,
                    detected_lang,
                    provider,
                    now,
                ),
            )
            # Evict least-recently-used rows if above cap
            cur_count = self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]
            overflow = cur_count - self.max_entries
            if overflow > 0:
                self._conn.execute(
                    """
                    DELETE FROM translations
                    WHERE rowid IN (
                        SELECT rowid FROM translations
                        ORDER BY last_used ASC, hit_count ASC
                        LIMIT ?
                    )
                    """,
                    (overflow,),
                )
            self._conn.commit()

    def get_due_entries(self, limit: int = 500) -> List[VocabEntry]:
        """Return entries due for review now (or all entries if none are due)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM vocab
                WHERE next_review_at IS NULL OR next_review_at <= ?
                ORDER BY COALESCE(next_review_at, ''), created_at ASC
                LIMIT ?
                """,
                (now_iso, int(limit)),
            ).fetchall()
            if not rows:
                rows = self._conn.execute(
                    "SELECT * FROM vocab ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def record_review(self, entry_id: int, knew_it: bool) -> Optional[VocabEntry]:
        """Update SRS state after a flashcard review."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM vocab WHERE id = ?", (int(entry_id),)
            ).fetchone()
            if row is None:
                return None
            cur_count = int(row["review_count"] or 0)
            cur_interval = int(row["interval_days"] or 0)

            new_count = cur_count + 1
            if knew_it:
                new_interval = next_srs_interval(cur_interval)
                next_dt = datetime.now(timezone.utc) + timedelta(days=new_interval)
                next_iso = next_dt.isoformat()
            else:
                new_interval = 0
                next_iso = datetime.now(timezone.utc).isoformat()

            self._conn.execute(
                """
                UPDATE vocab
                SET review_count = ?, interval_days = ?, next_review_at = ?
                WHERE id = ?
                """,
                (new_count, new_interval, next_iso, int(entry_id)),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM vocab WHERE id = ?", (int(entry_id),)
            ).fetchone()
            return self._row_to_entry(updated) if updated else None

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()
            return int(row[0]) if row else 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM translations")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


class VocabDB:
    """Thread-safe personal vocabulary store (SQLite WAL mode)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else get_app_data_dir() / "vocab.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vocab (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    normalized_source TEXT NOT NULL UNIQUE,
                    source_text TEXT NOT NULL,
                    translation TEXT NOT NULL,
                    ipa TEXT NOT NULL DEFAULT '',
                    example TEXT NOT NULL DEFAULT '',
                    direction TEXT NOT NULL DEFAULT 'auto_uz',
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_vocab_created ON vocab(created_at DESC)"
            )
            # Non-destructive SRS migration (preserves all existing vocabulary rows)
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(vocab)").fetchall()
            }
            if "review_count" not in cols:
                self._conn.execute(
                    "ALTER TABLE vocab ADD COLUMN review_count INTEGER DEFAULT 0"
                )
            if "interval_days" not in cols:
                self._conn.execute(
                    "ALTER TABLE vocab ADD COLUMN interval_days INTEGER DEFAULT 0"
                )
            if "next_review_at" not in cols:
                self._conn.execute(
                    "ALTER TABLE vocab ADD COLUMN next_review_at TEXT"
                )
            self._conn.commit()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def exists(self, source_text: str) -> bool:
        norm = _normalize_key(source_text)
        if not norm:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM vocab WHERE normalized_source = ? LIMIT 1", (norm,)
            ).fetchone()
            return row is not None

    def add_entry(
        self,
        source_text: str,
        translation: str,
        ipa: str = "",
        example: str = "",
        direction: str = "auto_uz",
    ) -> tuple[bool, Optional[VocabEntry]]:
        """Insert a vocabulary entry if not already saved (case-insensitive normalized).

        Returns (created_new, entry).
        """
        norm = _normalize_key(source_text)
        clean_src = (source_text or "").strip()
        clean_tr = (translation or "").strip()
        if not norm or not clean_tr:
            return False, None
        now = time.time()
        with self._lock:
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO vocab (
                        normalized_source, source_text, translation,
                        ipa, example, direction, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (norm, clean_src, clean_tr, ipa or "", example or "", direction, now),
                )
                self._conn.commit()
                entry = VocabEntry(
                    id=int(cur.lastrowid),
                    source_text=clean_src,
                    translation=clean_tr,
                    ipa=ipa or "",
                    example=example or "",
                    direction=direction,
                    created_at=now,
                )
                return True, entry
            except sqlite3.IntegrityError:
                row = self._conn.execute(
                    "SELECT * FROM vocab WHERE normalized_source = ?", (norm,)
                ).fetchone()
                if row is None:
                    return False, None
                return False, self._row_to_entry(row)

    def delete_by_source(self, source_text: str) -> bool:
        norm = _normalize_key(source_text)
        if not norm:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM vocab WHERE normalized_source = ?", (norm,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_entry(self, entry_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM vocab WHERE id = ?", (int(entry_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def list_entries(self, query: str = "", limit: int = 1000) -> List[VocabEntry]:
        q = _normalize_key(query)
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM vocab
                    WHERE LOWER(source_text) LIKE ?
                       OR LOWER(translation) LIKE ?
                       OR LOWER(example) LIKE ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (like, like, like, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM vocab ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get_due_entries(self, limit: int = 500) -> List[VocabEntry]:
        """Return entries due for review now (or all entries if none are due)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM vocab
                WHERE next_review_at IS NULL OR next_review_at <= ?
                ORDER BY COALESCE(next_review_at, ''), created_at ASC
                LIMIT ?
                """,
                (now_iso, int(limit)),
            ).fetchall()
            if not rows:
                rows = self._conn.execute(
                    "SELECT * FROM vocab ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def record_review(self, entry_id: int, knew_it: bool) -> Optional[VocabEntry]:
        """Update SRS state after a flashcard review."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM vocab WHERE id = ?", (int(entry_id),)
            ).fetchone()
            if row is None:
                return None
            cur_count = int(row["review_count"] or 0)
            cur_interval = int(row["interval_days"] or 0)

            new_count = cur_count + 1
            if knew_it:
                new_interval = next_srs_interval(cur_interval)
                next_dt = datetime.now(timezone.utc) + timedelta(days=new_interval)
                next_iso = next_dt.isoformat()
            else:
                new_interval = 0
                next_iso = datetime.now(timezone.utc).isoformat()

            self._conn.execute(
                """
                UPDATE vocab
                SET review_count = ?, interval_days = ?, next_review_at = ?
                WHERE id = ?
                """,
                (new_count, new_interval, next_iso, int(entry_id)),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM vocab WHERE id = ?", (int(entry_id),)
            ).fetchone()
            return self._row_to_entry(updated) if updated else None

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM vocab").fetchone()
            return int(row[0]) if row else 0

    def export_anki_csv(self, output_path: Path | str) -> int:
        """Export vocabulary in Anki-ready CSV with UTF-8 BOM (utf-8-sig)."""
        entries = self.list_entries(limit=100_000)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Word", "Translation", "IPA", "Example"])
            for entry in entries:
                writer.writerow([
                    entry.source_text,
                    entry.translation,
                    entry.ipa,
                    entry.example,
                ])
        return len(entries)

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> VocabEntry:
        keys = row.keys()
        return VocabEntry(
            id=int(row["id"]),
            source_text=row["source_text"],
            translation=row["translation"],
            ipa=row["ipa"],
            example=row["example"],
            direction=row["direction"],
            created_at=float(row["created_at"]),
            review_count=int(row["review_count"] or 0) if "review_count" in keys else 0,
            interval_days=int(row["interval_days"] or 0) if "interval_days" in keys else 0,
            next_review_at=row["next_review_at"] if "next_review_at" in keys else None,
        )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
