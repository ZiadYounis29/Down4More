"""SQLite persistence layer for Down4More.

Uses Python's built-in `sqlite3` (WAL mode) so the exact same code runs on
Desktop and inside Android Chaquopy. All writes and reads are serialized with
a threading lock so background download workers and FastAPI handlers never
collide.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..schemas import (
    AppSettings,
    AppSettingsPatch,
    DownloadItem,
    SingleExtras,
    model_copy_compat,
    model_dump_compat,
    model_dump_json_compat,
    model_validate_json_compat,
)

DEFAULT_DOWNLOAD_DIR = os.environ.get(
    'DOWN4MORE_DOWNLOAD_DIR',
    str(Path.home() / 'Downloads' / 'Down4More'),
)
DEFAULT_DB_PATH = str(Path.home() / '.down4more' / 'down4more.db')

# Sentinel distinguishing "argument omitted (keep existing DB value)" from "explicitly None (clear to NULL)"
_UNSET = object()


class Database:
    """Thread-safe SQLite store for downloads, history, and app settings."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        if str(self.db_path) != ':memory:':
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep a persistent connection when using ':memory:' in tests;
        # for file DBs, reusing one guarded connection with WAL is fast and safe.
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.init()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def init(self) -> None:
        """Create tables and seed the default settings row if missing."""
        with self._tx() as conn:
            if str(self.db_path) != ':memory:':
                conn.execute('PRAGMA journal_mode=WAL;')
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id           TEXT PRIMARY KEY,
                    status       TEXT NOT NULL,
                    priority     INTEGER NOT NULL,
                    dismissed    INTEGER NOT NULL DEFAULT 0,
                    part_path    TEXT,
                    output_path  TEXT,
                    title        TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    extras_json  TEXT,
                    started_at   TEXT,
                    finished_at  TEXT
                )
                """
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_downloads_visible ON downloads (dismissed, priority)'
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_downloads_history ON downloads (status, finished_at)'
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    id                INTEGER PRIMARY KEY CHECK (id = 1),
                    download_dir      TEXT NOT NULL,
                    max_concurrent    INTEGER NOT NULL,
                    default_quality   TEXT NOT NULL,
                    default_format    TEXT NOT NULL,
                    ytdlp_channel     TEXT NOT NULL DEFAULT 'stable',
                    auto_retries      INTEGER NOT NULL DEFAULT 3,
                    speed_limit_kbps  INTEGER,
                    collision_mode    TEXT NOT NULL DEFAULT 'rename',
                    keep_part_on_fail INTEGER NOT NULL DEFAULT 1,
                    cookies_browser   TEXT NOT NULL DEFAULT 'none'
                )
                """
            )
            # Safe migrations if DB was created before newer columns existed
            cols = {r['name'] for r in conn.execute('PRAGMA table_info(settings)').fetchall()}
            migrations = {
                'ytdlp_channel': "TEXT NOT NULL DEFAULT 'stable'",
                'auto_retries': 'INTEGER NOT NULL DEFAULT 3',
                'speed_limit_kbps': 'INTEGER',
                'collision_mode': "TEXT NOT NULL DEFAULT 'rename'",
                'keep_part_on_fail': 'INTEGER NOT NULL DEFAULT 1',
                'cookies_browser': "TEXT NOT NULL DEFAULT 'none'",
            }
            for col_name, col_def in migrations.items():
                if col_name not in cols:
                    conn.execute(f'ALTER TABLE settings ADD COLUMN {col_name} {col_def}')
            conn.execute(
                """
                INSERT OR IGNORE INTO settings (
                    id, download_dir, max_concurrent, default_quality, default_format,
                    ytdlp_channel, auto_retries, speed_limit_kbps, collision_mode,
                    keep_part_on_fail, cookies_browser
                )
                VALUES (1, ?, 3, '1080p', 'mp4', 'stable', 3, NULL, 'rename', 1, 'none')
                """,
                (DEFAULT_DOWNLOAD_DIR,),
            )

    def recover_interrupted(self) -> int:
        """Mark any active/queued jobs from a previous run as `paused`.

        Returns the number of recovered rows.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, payload_json FROM downloads WHERE status IN ('queued', 'downloading', 'processing')"
            ).fetchall()
            for row in rows:
                data = json.loads(row['payload_json'])
                data['status'] = 'paused'
                data['speedBps'] = None
                data['etaSec'] = None
                conn.execute(
                    "UPDATE downloads SET status = 'paused', payload_json = ? WHERE id = ?",
                    (json.dumps(data), row['id']),
                )
            return len(rows)

    def upsert_download(
        self,
        item: DownloadItem,
        *,
        extras: SingleExtras | None | object = _UNSET,
        part_path: str | None | object = _UNSET,
        output_path: str | None | object = _UNSET,
        dismissed: bool | object = _UNSET,
    ) -> None:
        """Insert or update a download row.

        Omitted keyword args preserve existing DB values; passing `None` explicitly clears them to NULL.
        """
        payload_json = model_dump_json_compat(item)
        with self._tx() as conn:
            existing = conn.execute(
                'SELECT dismissed, part_path, output_path, extras_json FROM downloads WHERE id = ?',
                (item.id,),
            ).fetchone()
            final_dismissed = (
                int(bool(dismissed))
                if dismissed is not _UNSET
                else (existing['dismissed'] if existing else 0)
            )
            final_part = (
                part_path
                if part_path is not _UNSET
                else (existing['part_path'] if existing else None)
            )
            final_out = (
                output_path
                if output_path is not _UNSET
                else (existing['output_path'] if existing else None)
            )
            if extras is _UNSET:
                final_extras = existing['extras_json'] if existing else None
            elif extras is None:
                final_extras = None
            else:
                final_extras = model_dump_json_compat(extras)  # type: ignore[arg-type]

            conn.execute(
                """
                INSERT INTO downloads (
                    id, status, priority, dismissed, part_path, output_path,
                    title, payload_json, extras_json, started_at, finished_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    priority = excluded.priority,
                    dismissed = excluded.dismissed,
                    part_path = excluded.part_path,
                    output_path = excluded.output_path,
                    title = excluded.title,
                    payload_json = excluded.payload_json,
                    extras_json = excluded.extras_json,
                    started_at = excluded.started_at,
                    finished_at = excluded.finished_at
                """,
                (
                    item.id,
                    item.status,
                    item.priority,
                    final_dismissed,
                    final_part,
                    final_out,
                    item.title,
                    payload_json,
                    final_extras,
                    item.startedAt,
                    item.finishedAt,
                ),
            )

    def get_download_record(self, download_id: str) -> tuple[DownloadItem, SingleExtras | None, str | None] | None:
        """Fetch a single stored DownloadItem along with its original SingleExtras and part_path."""
        with self._lock:
            row = self._conn.execute(
                'SELECT payload_json, extras_json, part_path FROM downloads WHERE id = ?',
                (download_id,),
            ).fetchone()
            if not row:
                return None
            item = model_validate_json_compat(DownloadItem, row['payload_json'])
            extras = (
                model_validate_json_compat(SingleExtras, row['extras_json'])
                if row['extras_json']
                else None
            )
            return item, extras, row['part_path']

    def list_visible_downloads(self) -> list[DownloadItem]:
        """Return all non-dismissed downloads ordered by priority."""
        with self._lock:
            rows = self._conn.execute(
                'SELECT payload_json FROM downloads WHERE dismissed = 0 ORDER BY priority ASC, rowid ASC'
            ).fetchall()
            return [model_validate_json_compat(DownloadItem, r['payload_json']) for r in rows]

    def list_history(self, query: str | None = None) -> list[DownloadItem]:
        """Return finished/failed downloads newest-first, optionally filtered by title."""
        with self._lock:
            q = (query or '').strip()
            if q:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM downloads
                    WHERE status IN ('done', 'failed')
                      AND LOWER(title) LIKE '%' || LOWER(?) || '%'
                    ORDER BY finished_at DESC, rowid DESC
                    """,
                    (q,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM downloads
                    WHERE status IN ('done', 'failed')
                    ORDER BY finished_at DESC, rowid DESC
                    """
                ).fetchall()
            return [model_validate_json_compat(DownloadItem, r['payload_json']) for r in rows]

    def set_dismissed(self, ids: list[str], dismissed: bool = True) -> None:
        """Hide completed/failed items from the Downloads view while keeping them in History."""
        if not ids:
            return
        placeholders = ','.join('?' for _ in ids)
        with self._tx() as conn:
            conn.execute(
                f"""
                UPDATE downloads SET dismissed = ?
                WHERE id IN ({placeholders}) AND status IN ('done', 'failed')
                """,
                [int(dismissed), *ids],
            )

    def delete_downloads(self, ids: list[str]) -> list[str]:
        """Permanently delete rows and return any recorded part_path values for cleanup."""
        if not ids:
            return []
        placeholders = ','.join('?' for _ in ids)
        with self._tx() as conn:
            rows = conn.execute(
                f'SELECT part_path FROM downloads WHERE id IN ({placeholders})',
                ids,
            ).fetchall()
            conn.execute(f'DELETE FROM downloads WHERE id IN ({placeholders})', ids)
            return [r['part_path'] for r in rows if r['part_path']]

    def get_settings(self) -> AppSettings:
        """Read the singleton settings row."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT download_dir, max_concurrent, default_quality, default_format,
                       ytdlp_channel, auto_retries, speed_limit_kbps, collision_mode,
                       keep_part_on_fail, cookies_browser
                FROM settings WHERE id = 1
                """
            ).fetchone()
            return AppSettings(
                downloadDir=row['download_dir'],
                maxConcurrent=row['max_concurrent'],
                defaultQuality=row['default_quality'],
                defaultFormat=row['default_format'],
                ytdlpChannel=row['ytdlp_channel'],
                autoRetries=row['auto_retries'],
                speedLimitKbps=row['speed_limit_kbps'],
                collisionMode=row['collision_mode'],
                keepPartOnFail=bool(row['keep_part_on_fail']),
                cookiesBrowser=row['cookies_browser'],
            )

    def update_settings(self, patch: AppSettingsPatch) -> AppSettings:
        """Apply partial updates to the singleton settings row and return the updated model."""
        current = self.get_settings()
        updates = model_dump_compat(patch, exclude_unset=True)
        # Keep non-nullable fields intact if explicitly passed None, except speedLimitKbps which IS nullable
        cleaned = {
            k: v for k, v in updates.items() if v is not None or k == 'speedLimitKbps'
        }
        updated = model_copy_compat(current, update=cleaned)
        with self._tx() as conn:
            conn.execute(
                """
                UPDATE settings
                SET download_dir = ?, max_concurrent = ?, default_quality = ?,
                    default_format = ?, ytdlp_channel = ?, auto_retries = ?,
                    speed_limit_kbps = ?, collision_mode = ?, keep_part_on_fail = ?,
                    cookies_browser = ?
                WHERE id = 1
                """,
                (
                    updated.downloadDir,
                    updated.maxConcurrent,
                    updated.defaultQuality,
                    updated.defaultFormat,
                    updated.ytdlpChannel,
                    updated.autoRetries,
                    updated.speedLimitKbps,
                    updated.collisionMode,
                    int(updated.keepPartOnFail),
                    updated.cookiesBrowser,
                ),
            )
        return updated
