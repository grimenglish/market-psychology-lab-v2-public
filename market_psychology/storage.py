from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import sqlite3
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .analysis import analyze_message
from .briefing import select_contrasting_profiles
from .models import AnalysisResult, ParsedMessage
from .privacy import (
    message_content_key,
    normalize_text,
    pseudonymize_author,
    redact_text,
)


UTC_NOW = lambda: datetime.now(timezone.utc).isoformat()


@dataclass
class IngestResult:
    upload_id: str
    total_rows: int
    inserted_rows: int
    skipped_rows: int
    new_message_rows: list[dict[str, Any]]
    new_analysis_rows: list[dict[str, Any]]
    upload_row: dict[str, Any]


class SQLiteRepository:
    """Persistent local store used directly or as a cache for Google Sheets."""

    def __init__(
        self,
        db_path: str | Path = "data/market_psychology.db",
        *,
        pseudonym_secret: str | None = None,
    ) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            str(self.path), check_same_thread=False, timeout=30
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self._init_schema()
        self.pseudonym_secret = self._get_or_create_meta(
            "pseudonym_secret", provided=pseudonym_secret
        )

    def close(self) -> None:
        self.connection.close()

    def _read_metrics(self, statement: str, args: list[Any]) -> list[sqlite3.Row]:
        if str(self.path) == ":memory:":
            return self.connection.execute(statement, args).fetchall()
        # Streamlit sessions can share a cached repository. Give aggregate
        # reads their own connection so simultaneous reruns do not share a
        # cursor or a cached statement on the write connection.
        with closing(sqlite3.connect(str(self.path), timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(statement, args).fetchall()

    def _init_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                name TEXT NOT NULL,
                source_kind TEXT NOT NULL,
                group_kind TEXT NOT NULL,
                consent_confirmed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(owner_id, name, source_kind, group_kind)
            );

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                upload_id TEXT,
                event_at TEXT NOT NULL,
                author_alias TEXT NOT NULL,
                author_key TEXT NOT NULL,
                text_redacted TEXT NOT NULL,
                raw_author TEXT,
                raw_text TEXT,
                content_key TEXT NOT NULL,
                occurrence_index INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(source_id) REFERENCES sources(id)
            );
            CREATE INDEX IF NOT EXISTS idx_messages_owner_source
                ON messages(owner_id, source_id, event_at);
            CREATE INDEX IF NOT EXISTS idx_messages_content_key
                ON messages(owner_id, source_id, content_key);

            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                message_id TEXT NOT NULL UNIQUE,
                owner_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                forecast TEXT NOT NULL,
                position TEXT NOT NULL,
                emotion TEXT NOT NULL,
                target TEXT NOT NULL,
                horizon TEXT NOT NULL,
                stance TEXT NOT NULL,
                polarity_score REAL NOT NULL,
                confidence REAL NOT NULL,
                sarcasm_flag INTEGER NOT NULL,
                sarcasm_confidence REAL NOT NULL,
                is_relevant INTEGER NOT NULL,
                is_bot INTEGER NOT NULL,
                is_quote INTEGER NOT NULL,
                expression_types TEXT NOT NULL,
                rationale TEXT NOT NULL,
                analyzer_version TEXT NOT NULL,
                ai_reviewed INTEGER NOT NULL DEFAULT 0,
                reviewed_at TEXT,
                reviewed_by TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_analyses_owner_source
                ON analyses(owner_id, source_id, stance);

            CREATE TABLE IF NOT EXISTS uploads (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_hash TEXT,
                total_rows INTEGER NOT NULL,
                inserted_rows INTEGER NOT NULL,
                skipped_rows INTEGER NOT NULL,
                parser_version TEXT NOT NULL,
                created_at TEXT NOT NULL,
                chat_start TEXT,
                chat_end TEXT,
                store_original INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS corrections (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL,
                created_by TEXT,
                FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS ai_usage (
                month_key TEXT NOT NULL,
                owner_id TEXT NOT NULL,
                calls INTEGER NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(owner_id, month_key)
            );

            CREATE TABLE IF NOT EXISTS legacy_baselines (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                name TEXT NOT NULL,
                source_file TEXT,
                payload_json TEXT NOT NULL,
                imported_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS deletion_log (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                criterion TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                source_id TEXT,
                upload_id TEXT,
                message_count INTEGER NOT NULL DEFAULT 0,
                analysis_count INTEGER NOT NULL DEFAULT 0,
                correction_count INTEGER NOT NULL DEFAULT 0,
                upload_count INTEGER NOT NULL DEFAULT 0,
                remove_upload_logs INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                completed_at TEXT,
                error TEXT
            );
            """
        )
        # Older local databases need these columns without losing their data.
        self._ensure_column("messages", "upload_id", "TEXT")
        self._ensure_column("uploads", "chat_start", "TEXT")
        self._ensure_column("uploads", "chat_end", "TEXT")
        self._ensure_column(
            "uploads", "store_original", "INTEGER NOT NULL DEFAULT 0"
        )
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_upload "
            "ON messages(owner_id, upload_id)"
        )
        self.connection.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {
            str(row[1])
            for row in self.connection.execute(f"PRAGMA table_info({table})")
        }
        if column not in columns:
            self.connection.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )

    def _get_or_create_meta(self, key: str, provided: str | None = None) -> str:
        row = self.connection.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        if row:
            return str(row["value"])
        value = provided or secrets.token_urlsafe(32)
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?)", (key, value)
        )
        self.connection.commit()
        return value

    @staticmethod
    def _row_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        return dict(row)

    def ensure_source(
        self,
        owner_id: str,
        name: str,
        source_kind: str = "open_chat",
        group_kind: str = "general",
        consent_confirmed: bool = False,
    ) -> dict[str, Any]:
        existing = self.connection.execute(
            """
            SELECT * FROM sources
            WHERE owner_id = ? AND name = ? AND source_kind = ? AND group_kind = ?
            """,
            (owner_id, name.strip(), source_kind, group_kind),
        ).fetchone()
        if existing:
            return self._row_dict(existing)
        source_id = hashlib.sha256(
            f"{owner_id}\x1f{name.strip()}\x1f{source_kind}\x1f{group_kind}".encode(
                "utf-8"
            )
        ).hexdigest()[:24]
        row = {
            "id": source_id,
            "owner_id": owner_id,
            "name": name.strip(),
            "source_kind": source_kind,
            "group_kind": group_kind,
            "consent_confirmed": int(consent_confirmed),
            "created_at": UTC_NOW(),
        }
        self.connection.execute(
            """
            INSERT OR IGNORE INTO sources
            (id, owner_id, name, source_kind, group_kind, consent_confirmed, created_at)
            VALUES (:id, :owner_id, :name, :source_kind, :group_kind,
                    :consent_confirmed, :created_at)
            """,
            row,
        )
        self.connection.commit()
        return row

    def list_sources(self, owner_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM sources WHERE owner_id = ? ORDER BY name, group_kind",
            (owner_id,),
        ).fetchall()
        return [self._row_dict(row) for row in rows]

    def list_uploads(
        self,
        owner_id: str,
        source_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where = ["u.owner_id = ?"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("u.source_id = ?")
            args.append(source_id)
        rows = self.connection.execute(
            f"""
            SELECT u.*, s.name AS source_name, s.source_kind, s.group_kind,
                   COUNT(m.id) AS linked_message_count
            FROM uploads u
            LEFT JOIN sources s ON s.id = u.source_id
            LEFT JOIN messages m ON m.upload_id = u.id
            WHERE {' AND '.join(where)}
            GROUP BY u.id
            ORDER BY u.created_at DESC
            """,
            args,
        ).fetchall()
        return [self._row_dict(row) for row in rows]

    def ingest(
        self,
        owner_id: str,
        source: dict[str, Any],
        messages: Iterable[ParsedMessage],
        *,
        file_name: str = "manual",
        file_hash: str | None = None,
        store_original: bool = False,
        parser_version: str = "kakao-2.0.0",
    ) -> IngestResult:
        parsed = list(messages)
        upload_id = str(uuid.uuid4())
        stored_at = UTC_NOW()
        chat_start = (
            min(message.event_at for message in parsed).isoformat(sep=" ")
            if parsed
            else None
        )
        chat_end = (
            max(message.event_at for message in parsed).isoformat(sep=" ")
            if parsed
            else None
        )
        existing = self.connection.execute(
            """
            SELECT content_key, COUNT(*) AS count
            FROM messages
            WHERE owner_id = ? AND source_id = ?
            GROUP BY content_key
            """,
            (owner_id, source["id"]),
        ).fetchall()
        existing_counts: Counter[str] = Counter(
            {row["content_key"]: int(row["count"]) for row in existing}
        )
        upload_counts: Counter[str] = Counter()
        new_message_rows: list[dict[str, Any]] = []
        new_analysis_rows: list[dict[str, Any]] = []

        with self.connection:
            for message in parsed:
                event_at = message.event_at.isoformat(sep=" ")
                alias, participant_key = pseudonymize_author(
                    message.author,
                    self.pseudonym_secret,
                    f"{owner_id}\x1f{source['id']}",
                )
                normalized = normalize_text(message.text)
                key = message_content_key(event_at, participant_key, normalized)
                upload_counts[key] += 1

                # The occurrence number preserves two real identical messages in
                # one export while suppressing a re-upload with the same count.
                occurrence_index = upload_counts[key]
                if existing_counts[key] >= occurrence_index:
                    continue

                message_id = str(uuid.uuid4())
                message_row = {
                    "id": message_id,
                    "owner_id": owner_id,
                    "source_id": source["id"],
                    "upload_id": upload_id,
                    "event_at": event_at,
                    "author_alias": alias,
                    "author_key": participant_key,
                    "text_redacted": redact_text(message.text),
                    "raw_author": message.author if store_original else None,
                    "raw_text": message.text if store_original else None,
                    "content_key": key,
                    "occurrence_index": occurrence_index,
                    "created_at": stored_at,
                }
                self.connection.execute(
                    """
                    INSERT INTO messages
                    (id, owner_id, source_id, upload_id, event_at, author_alias, author_key,
                     text_redacted, raw_author, raw_text, content_key,
                     occurrence_index, created_at)
                    VALUES (:id, :owner_id, :source_id, :upload_id, :event_at, :author_alias,
                            :author_key, :text_redacted, :raw_author, :raw_text,
                            :content_key, :occurrence_index, :created_at)
                    """,
                    message_row,
                )
                existing_counts[key] += 1
                result = analyze_message(message, author=message.author)
                analysis_row = self._analysis_row(
                    result, message_id, owner_id, source["id"]
                )
                self.connection.execute(
                    """
                    INSERT INTO analyses
                    (id, message_id, owner_id, source_id, forecast, position, emotion,
                     target, horizon, stance, polarity_score, confidence,
                     sarcasm_flag, sarcasm_confidence, is_relevant, is_bot,
                     is_quote, expression_types, rationale, analyzer_version,
                     ai_reviewed, reviewed_at, reviewed_by, created_at)
                    VALUES (:id, :message_id, :owner_id, :source_id, :forecast,
                            :position, :emotion, :target, :horizon, :stance,
                            :polarity_score, :confidence, :sarcasm_flag,
                            :sarcasm_confidence, :is_relevant, :is_bot, :is_quote,
                            :expression_types, :rationale, :analyzer_version,
                            :ai_reviewed, :reviewed_at, :reviewed_by, :created_at)
                    """,
                    analysis_row,
                )
                new_message_rows.append(message_row)
                new_analysis_rows.append(analysis_row)

        upload_row = {
            "id": upload_id,
            "owner_id": owner_id,
            "source_id": source["id"],
            "file_name": file_name,
            "file_hash": file_hash,
            "total_rows": len(parsed),
            "inserted_rows": len(new_message_rows),
            "skipped_rows": len(parsed) - len(new_message_rows),
            "parser_version": parser_version,
            "created_at": stored_at,
            "chat_start": chat_start,
            "chat_end": chat_end,
            "store_original": int(store_original),
        }
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO uploads
                (id, owner_id, source_id, file_name, file_hash, total_rows,
                 inserted_rows, skipped_rows, parser_version, created_at,
                 chat_start, chat_end, store_original)
                VALUES (:id, :owner_id, :source_id, :file_name, :file_hash,
                        :total_rows, :inserted_rows, :skipped_rows,
                        :parser_version, :created_at, :chat_start, :chat_end,
                        :store_original)
                """,
                upload_row,
            )
        return IngestResult(
            upload_id=upload_id,
            total_rows=len(parsed),
            inserted_rows=len(new_message_rows),
            skipped_rows=len(parsed) - len(new_message_rows),
            new_message_rows=new_message_rows,
            new_analysis_rows=new_analysis_rows,
            upload_row=upload_row,
        )

    @staticmethod
    def _append_date_filters(
        where: list[str],
        args: list[Any],
        field: str,
        start_date: str | None,
        end_date: str | None,
    ) -> None:
        if start_date:
            where.append(f"substr({field}, 1, 10) >= ?")
            args.append(start_date)
        if end_date:
            where.append(f"substr({field}, 1, 10) <= ?")
            args.append(end_date)

    def preview_delete(
        self,
        owner_id: str,
        *,
        criterion: str = "stored",
        start_date: str | None = None,
        end_date: str | None = None,
        source_id: str | None = None,
        upload_id: str | None = None,
    ) -> dict[str, Any]:
        """Build a deletion plan without changing any data."""

        if criterion not in {"stored", "event", "upload"}:
            raise ValueError("criterion must be stored, event, or upload")
        where = ["m.owner_id = ?"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        if criterion == "upload":
            if not upload_id:
                raise ValueError("upload_id is required for upload deletion")
            where.append("m.upload_id = ?")
            args.append(upload_id)
        else:
            field = "m.event_at" if criterion == "event" else "m.created_at"
            self._append_date_filters(where, args, field, start_date, end_date)

        message_rows = self.connection.execute(
            f"SELECT m.id FROM messages m WHERE {' AND '.join(where)}", args
        ).fetchall()
        message_ids = [str(row["id"]) for row in message_rows]
        analysis_count = 0
        correction_count = 0
        if message_ids:
            placeholders = ",".join("?" for _ in message_ids)
            analysis_count = int(
                self.connection.execute(
                    f"SELECT COUNT(*) FROM analyses WHERE owner_id = ? "
                    f"AND message_id IN ({placeholders})",
                    [owner_id, *message_ids],
                ).fetchone()[0]
            )
            correction_count = int(
                self.connection.execute(
                    f"SELECT COUNT(*) FROM corrections WHERE owner_id = ? "
                    f"AND message_id IN ({placeholders})",
                    [owner_id, *message_ids],
                ).fetchone()[0]
            )

        upload_where = ["owner_id = ?"]
        upload_args: list[Any] = [owner_id]
        if source_id:
            upload_where.append("source_id = ?")
            upload_args.append(source_id)
        if upload_id:
            upload_where.append("id = ?")
            upload_args.append(upload_id)
        elif criterion == "event":
            if start_date:
                upload_where.append(
                    "(chat_end IS NULL OR substr(chat_end, 1, 10) >= ?)"
                )
                upload_args.append(start_date)
            if end_date:
                upload_where.append(
                    "(chat_start IS NULL OR substr(chat_start, 1, 10) <= ?)"
                )
                upload_args.append(end_date)
        else:
            self._append_date_filters(
                upload_where, upload_args, "created_at", start_date, end_date
            )
        upload_rows = self.connection.execute(
            f"SELECT id FROM uploads WHERE {' AND '.join(upload_where)}", upload_args
        ).fetchall()
        upload_ids = [str(row["id"]) for row in upload_rows]
        return {
            "owner_id": owner_id,
            "criterion": criterion,
            "start_date": start_date,
            "end_date": end_date,
            "source_id": source_id,
            "upload_id": upload_id,
            "message_ids": message_ids,
            "upload_ids": upload_ids,
            "message_count": len(message_ids),
            "analysis_count": analysis_count,
            "correction_count": correction_count,
            "upload_count": len(upload_ids),
        }

    def record_deletion_log(
        self,
        owner_id: str,
        plan: dict[str, Any],
        *,
        message_count: int,
        analysis_count: int,
        correction_count: int,
        upload_count: int,
        remove_upload_logs: bool,
        status: str = "completed",
        error: str | None = None,
    ) -> dict[str, Any]:
        row = {
            "id": str(uuid.uuid4()),
            "owner_id": owner_id,
            "requested_at": UTC_NOW(),
            "criterion": str(plan.get("criterion", "")),
            "start_date": plan.get("start_date"),
            "end_date": plan.get("end_date"),
            "source_id": plan.get("source_id"),
            "upload_id": plan.get("upload_id"),
            "message_count": int(message_count),
            "analysis_count": int(analysis_count),
            "correction_count": int(correction_count),
            "upload_count": int(upload_count),
            "remove_upload_logs": int(remove_upload_logs),
            "status": status,
            "completed_at": UTC_NOW() if status == "completed" else None,
            "error": error,
        }
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO deletion_log
                (id, owner_id, requested_at, criterion, start_date, end_date,
                 source_id, upload_id, message_count, analysis_count,
                 correction_count, upload_count, remove_upload_logs, status,
                 completed_at, error)
                VALUES (:id, :owner_id, :requested_at, :criterion, :start_date,
                        :end_date, :source_id, :upload_id, :message_count,
                        :analysis_count, :correction_count, :upload_count,
                        :remove_upload_logs, :status, :completed_at, :error)
                """,
                row,
            )
        return row

    def delete_by_plan(
        self,
        owner_id: str,
        plan: dict[str, Any],
        *,
        remove_upload_logs: bool = False,
    ) -> dict[str, Any]:
        message_ids = [str(value) for value in plan.get("message_ids", [])]
        upload_ids = [str(value) for value in plan.get("upload_ids", [])]
        analysis_count = 0
        correction_count = 0
        with self.connection:
            if message_ids:
                placeholders = ",".join("?" for _ in message_ids)
                analysis_count = int(
                    self.connection.execute(
                        f"SELECT COUNT(*) FROM analyses WHERE owner_id = ? "
                        f"AND message_id IN ({placeholders})",
                        [owner_id, *message_ids],
                    ).fetchone()[0]
                )
                correction_count = int(
                    self.connection.execute(
                        f"SELECT COUNT(*) FROM corrections WHERE owner_id = ? "
                        f"AND message_id IN ({placeholders})",
                        [owner_id, *message_ids],
                    ).fetchone()[0]
                )
                self.connection.execute(
                    f"DELETE FROM messages WHERE owner_id = ? "
                    f"AND id IN ({placeholders})",
                    [owner_id, *message_ids],
                )
            if remove_upload_logs and upload_ids:
                placeholders = ",".join("?" for _ in upload_ids)
                self.connection.execute(
                    f"DELETE FROM uploads WHERE owner_id = ? "
                    f"AND id IN ({placeholders})",
                    [owner_id, *upload_ids],
                )
        log = self.record_deletion_log(
            owner_id,
            plan,
            message_count=len(message_ids),
            analysis_count=analysis_count,
            correction_count=correction_count,
            upload_count=len(upload_ids) if remove_upload_logs else 0,
            remove_upload_logs=remove_upload_logs,
        )
        return {
            **plan,
            "analysis_count": analysis_count,
            "correction_count": correction_count,
            "deleted_upload_count": len(upload_ids) if remove_upload_logs else 0,
            "deletion_log": log,
        }

    def list_deletion_logs(
        self, owner_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM deletion_log WHERE owner_id = ? "
            "ORDER BY requested_at DESC LIMIT ?",
            (owner_id, limit),
        ).fetchall()
        return [self._row_dict(row) for row in rows]

    @staticmethod
    def _analysis_row(
        result: AnalysisResult,
        message_id: str,
        owner_id: str,
        source_id: str,
    ) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "message_id": message_id,
            "owner_id": owner_id,
            "source_id": source_id,
            "forecast": result.forecast,
            "position": result.position,
            "emotion": result.emotion,
            "target": result.target,
            "horizon": result.horizon,
            "stance": result.stance,
            "polarity_score": result.polarity_score,
            "confidence": result.confidence,
            "sarcasm_flag": int(result.sarcasm_flag),
            "sarcasm_confidence": result.sarcasm_confidence,
            "is_relevant": int(result.is_relevant),
            "is_bot": int(result.is_bot),
            "is_quote": int(result.is_quote),
            "expression_types": json.dumps(
                result.expression_types, ensure_ascii=False
            ),
            "rationale": result.rationale,
            "analyzer_version": result.analyzer_version,
            "ai_reviewed": int(result.ai_reviewed),
            "reviewed_at": None,
            "reviewed_by": None,
            "created_at": UTC_NOW(),
        }

    def overview(self, owner_id: str, source_id: str | None = None) -> dict[str, Any]:
        where = "m.owner_id = ?"
        args: list[Any] = [owner_id]
        if source_id:
            where += " AND m.source_id = ?"
            args.append(source_id)
        row = self.connection.execute(
            f"""
            SELECT
              COUNT(*) AS messages,
              SUM(CASE WHEN a.is_relevant = 1 AND a.is_bot = 0 THEN 1 ELSE 0 END) AS relevant,
              SUM(CASE WHEN a.is_relevant = 1 AND a.is_bot = 0
                       AND a.stance NOT IN ('unknown', 'neutral')
                       THEN 1 ELSE 0 END) AS directional,
              COUNT(DISTINCT m.author_key) AS participants,
              COUNT(DISTINCT m.source_id) AS sources,
              SUM(CASE WHEN a.sarcasm_flag = 1 AND a.is_bot = 0 THEN 1 ELSE 0 END) AS sarcasm_suspected,
              SUM(CASE WHEN a.is_bot = 1 THEN 1 ELSE 0 END) AS bot_messages
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE {where}
            """,
            args,
        ).fetchone()
        data = dict(row) if row else {}
        for key in (
            "messages",
            "relevant",
            "directional",
            "participants",
            "sources",
            "sarcasm_suspected",
            "bot_messages",
        ):
            data[key] = int(data.get(key) or 0)
        data["classification_rate"] = (
            data["relevant"] / data["messages"] if data["messages"] else 0.0
        )
        data["directional_rate"] = (
            data["directional"] / data["messages"] if data["messages"] else 0.0
        )
        return data

    def daily_metrics(
        self,
        owner_id: str,
        source_id: str | None = None,
        source_kind: str | None = None,
        *,
        through: str | None = None,
    ) -> list[dict[str, Any]]:
        where = ["m.owner_id = ?", "a.is_relevant = 1", "a.is_bot = 0"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        if source_kind:
            where.append("s.source_kind = ?")
            args.append(source_kind)
        if through:
            where.append("m.event_at <= ?")
            args.append(through)
        rows = self._read_metrics(
            f"""
            SELECT substr(m.event_at, 1, 10) AS day, m.source_id, s.group_kind, m.author_key, a.stance,
                   COUNT(*) AS count, AVG(a.confidence) AS confidence,
                   AVG(a.polarity_score) AS polarity,
                   SUM(a.position = 'long') AS long_count,
                   SUM(a.position = 'short') AS short_count,
                   SUM(a.position = 'mixed') AS mixed_position_count,
                   SUM(a.position = 'flat') AS flat_count,
                   SUM(a.is_quote = 1) AS quote_count,
                   SUM(a.sarcasm_flag = 1) AS sarcasm_count,
                   SUM(a.expression_types LIKE '%trade_action%') AS trade_action_count,
                   SUM(CASE WHEN a.is_quote = 0 THEN
                       CASE a.stance
                           WHEN 'bullish' THEN 1.0 WHEN 'euphoric' THEN 1.0
                           WHEN 'bearish' THEN -1.0 WHEN 'skeptical' THEN -0.65
                           ELSE 0.0 END * a.confidence
                           * CASE WHEN a.sarcasm_flag = 1 THEN 0.35 ELSE 1.0 END
                       ELSE 0.0 END) AS participant_weight
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            JOIN sources s ON s.id = m.source_id
            WHERE {' AND '.join(where)}
            GROUP BY day, m.source_id, m.author_key, a.stance
            ORDER BY day
            """,
            args,
        )
        grouped: dict[str, dict[str, Any]] = {}
        people: dict[str, dict[tuple[str, str, str], list[float]]] = defaultdict(dict)
        counts = ("long_count", "short_count", "mixed_position_count", "flat_count", "quote_count", "sarcasm_count", "trade_action_count")
        for row in rows:
            day = str(row["day"])
            item = grouped.setdefault(
                day,
                {
                    "day": day,
                    "bearish": 0,
                    "skeptical": 0,
                    "neutral": 0,
                    "bullish": 0,
                    "euphoric": 0,
                    "mixed": 0,
                    "hope": 0,
                    "classified": 0,
                    "confidence": 0.0,
                    "polarity": 0.0,
                },
            )
            stance = str(row["stance"])
            count = int(row["count"])
            if stance in {"bearish", "skeptical", "neutral", "bullish", "euphoric", "mixed", "hope", "unknown"}:
                item[stance] = item.get(stance, 0) + count
            item["classified"] += count
            item["confidence"] += float(row["confidence"] or 0) * count
            item["polarity"] += float(row["polarity"] or 0) * count
            for key in counts:
                item[key] = item.get(key, 0) + int(row[key] or 0)
            key = (str(row["group_kind"]), str(row["source_id"]), str(row["author_key"]))
            person = people[day].setdefault(key, [0, 0.0])
            person[0] += count - int(row["quote_count"] or 0)
            person[1] += float(row["participant_weight"] or 0.0)
            if stance in {"bullish", "euphoric", "bearish", "skeptical"}:
                key = "bullish_weight" if stance in {"bullish", "euphoric"} else "bearish_weight"
                item[key] = item.get(key, 0.0) + float(row["confidence"] or 0) * count
        for item in grouped.values():
            denominator = item["classified"] or 1
            item["confidence"] = round(item["confidence"] / denominator, 4)
            item["polarity"] = round(item["polarity"] / denominator, 4)
            participants = people[item["day"]]
            person_signals = [weight / count for count, weight in participants.values() if count]
            item["authors"] = len(participants)
            item["participant_signal"] = round(sum(person_signals) / max(1, len(person_signals)), 4)
            rooms: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
            for (group, room, _author), (count, weight) in participants.items():
                if count:
                    rooms[group, room].append((count, weight / count))
            groups: dict[str, list[float]] = defaultdict(list)
            for (group, _room), voices in rooms.items():
                if len(voices) >= 3 and sum(count for count, _ in voices) >= 12:
                    groups[group].append(sum(signal for _, signal in voices) / len(voices))
            group_signals = {group: round(sum(scores) / len(scores), 4) for group, scores in groups.items()}
            item["group_signals"] = group_signals
            item["room_count"] = len(rooms)
            item["eligible_room_count"] = sum(len(values) for values in groups.values())
            if group_signals:
                item["balanced_signal"] = round(sum(group_signals.values()) / len(group_signals), 4)
            item.setdefault("bullish_weight", 0.0)
            item.setdefault("bearish_weight", 0.0)
            item["quote_rate"] = round(item["quote_count"] / denominator, 4)
            item["sarcasm_rate"] = round(item["sarcasm_count"] / denominator, 4)
            item["position_balance"] = round(
                (item["long_count"] - item["short_count"]) / denominator,
                4,
            )
        return list(grouped.values())

    def intraday_checkpoints(
        self, owner_id: str, source_id: str | None, day: str
    ) -> list[str]:
        """Choose observed hourly endpoints with enough chat on both sides."""
        where = ["m.owner_id = ?", "substr(m.event_at, 1, 10) = ?", "a.is_relevant = 1", "a.is_bot = 0"]
        args = [owner_id, day]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        hours = self._read_metrics(
            f"""
            SELECT MAX(m.event_at) AS observed_at, COUNT(*) AS total
            FROM messages m JOIN analyses a ON a.message_id = m.id
            WHERE {' AND '.join(where)}
            GROUP BY substr(m.event_at, 1, 13)
            ORDER BY observed_at
            """,
            args,
        )
        if not hours:
            return []
        total = sum(row["total"] for row in hours)
        targets = iter(sorted({max(30, total * fraction // 4) for fraction in (1, 2, 3)}))
        target = next(targets, None)
        cumulative = 0
        checkpoints = []
        for row in hours[:-1]:
            cumulative += row["total"]
            if target is not None and target <= cumulative <= total - 20:
                checkpoints.append(row["observed_at"])
                while target is not None and target <= cumulative:
                    target = next(targets, None)
        return [*checkpoints, hours[-1]["observed_at"]]

    def conversation_rows(
        self,
        owner_id: str,
        source_id: str | None = None,
        *,
        limit: int | None = 12000,
        relevant_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Return chronological, redacted rows for context-aware analysis.

        This deliberately exposes no raw author/text fields.  It gives the
        optional ChatGPT pass enough timeline context to detect a participant
        changing from long to short or from confidence to capitulation, which
        cannot be recovered from stance totals alone.
        """

        where = ["m.owner_id = ?", "a.is_bot = 0"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        if relevant_only:
            where.append("a.is_relevant = 1")
        rows = self.connection.execute(
            f"""
            SELECT m.event_at, m.author_key, m.author_alias, m.text_redacted,
                   a.forecast, a.position, a.emotion, a.target, a.horizon,
                   a.stance, a.polarity_score, a.confidence,
                   a.sarcasm_flag, a.is_quote, a.expression_types
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE {' AND '.join(where)}
            ORDER BY m.event_at, m.created_at, m.rowid
            {"LIMIT ?" if limit is not None else ""}
            """,
            args + ([max(1, int(limit))] if limit is not None else []),
        ).fetchall()
        return [self._row_dict(row) for row in rows]

    def refresh_rules(self, owner_id: str, *, batch_size: int = 1500) -> int:
        """Refresh derived classifications without writing messages or reviews."""

        fields = (
            "forecast", "position", "emotion", "target", "horizon", "stance",
            "polarity_score", "confidence", "sarcasm_flag", "sarcasm_confidence",
            "is_relevant", "is_bot", "is_quote", "expression_types", "rationale",
            "analyzer_version",
        )
        old_versions = ("rules-2.0.0", "hybrid-rules-3.0.0")
        updated, cursor = 0, 0
        while True:
            rows = self.connection.execute(
                """
                SELECT a.rowid, a.id, a.is_bot, m.raw_author, m.raw_text, m.text_redacted
                FROM analyses a JOIN messages m ON m.id = a.message_id
                WHERE a.owner_id = ? AND a.ai_reviewed = 0 AND a.reviewed_at IS NULL
                  AND a.analyzer_version IN (?, ?) AND a.rowid > ?
                ORDER BY a.rowid LIMIT ?
                """,
                (owner_id, *old_versions, cursor, batch_size),
            ).fetchall()
            if not rows:
                return updated
            records = []
            for row in rows:
                line = row["raw_text"] or row["text_redacted"]
                author = row["raw_author"] or ""
                result = analyze_message(line, author)
                if not author and row["is_bot"] and ("[URL]" in line or "시가총액" in line):
                    result.is_bot = True
                    result.is_relevant = False
                values = result.to_dict()
                values["expression_types"] = json.dumps(result.expression_types, ensure_ascii=False)
                records.append(tuple(values[field] for field in fields) + (owner_id, row["id"], *old_versions))
            with self.connection:
                change = self.connection.executemany(
                    f"""
                    UPDATE analyses SET {', '.join(f'{field} = ?' for field in fields)}
                    WHERE owner_id = ? AND id = ? AND ai_reviewed = 0
                      AND reviewed_at IS NULL AND analyzer_version IN (?, ?)
                    """,
                    records,
                )
            updated += change.rowcount
            cursor = rows[-1]["rowid"]

    def participant_profiles(
        self,
        owner_id: str,
        source_id: str | None = None,
        *,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Return three distinct, evidence-backed investor perspectives.

        Selection deliberately favors contrasting direction scores rather than
        simply picking the three most talkative participants. This keeps the
        dashboard useful when a room contains a bullish anchor, a cautious
        anchor, and a mixed/observing voice.
        """

        where = ["m.owner_id = ?", "a.is_relevant = 1", "a.is_bot = 0"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        predicate = " AND ".join(where)
        summary_rows = self.connection.execute(
            f"""
            SELECT m.author_key, m.author_alias,
                   COUNT(*) AS message_count,
                   SUM(CASE WHEN a.stance IN ('bullish', 'euphoric') THEN 1 ELSE 0 END) AS bullish_count,
                   SUM(CASE WHEN a.stance IN ('bearish', 'skeptical') THEN 1 ELSE 0 END) AS bearish_count,
                   SUM(CASE WHEN a.stance IN ('mixed', 'neutral', 'hope') THEN 1 ELSE 0 END) AS mixed_count,
                   AVG(a.polarity_score) AS avg_polarity,
                   AVG(a.confidence) AS avg_confidence,
                   COUNT(DISTINCT substr(m.event_at, 1, 10)) AS active_days,
                   MAX(m.event_at) AS last_event_at
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE {predicate}
            GROUP BY m.author_key, m.author_alias
            ORDER BY message_count DESC
            """,
            args,
        ).fetchall()
        if not summary_rows:
            return []

        relevant_total = sum(int(row["message_count"] or 0) for row in summary_rows)
        profiles: list[dict[str, Any]] = []
        for summary in summary_rows:
            author_key = str(summary["author_key"])
            detail_rows = [
                self._row_dict(row)
                for row in self.connection.execute(
                f"""
                SELECT m.event_at, m.text_redacted,
                       a.forecast, a.position, a.emotion, a.target, a.horizon,
                       a.stance, a.polarity_score, a.confidence,
                       a.sarcasm_flag, a.rationale
                FROM messages m
                JOIN analyses a ON a.message_id = m.id
                WHERE {predicate} AND m.author_key = ?
                ORDER BY m.event_at DESC
                LIMIT 120
                """,
                args + [author_key],
                ).fetchall()
            ]
            # Google Sheets restores can contain older/partial rows.  Convert
            # them to dictionaries and use defaults so one malformed detail
            # row cannot take down the entire dashboard.
            stance_counts = Counter(str(row.get("stance", "unknown")) for row in detail_rows)
            position_counts = Counter(
                str(row.get("position", "unknown"))
                for row in detail_rows
                if str(row.get("position", "unknown")) not in {"unknown", ""}
            )
            target_counts = Counter(
                str(row.get("target", "general"))
                for row in detail_rows
                if str(row.get("target", "general")) not in {"general", ""}
            )
            horizon_counts = Counter(
                str(row.get("horizon", "unknown"))
                for row in detail_rows
                if str(row.get("horizon", "unknown")) not in {"unknown", ""}
            )
            emotion_counts = Counter(
                str(row.get("emotion", "unknown"))
                for row in detail_rows
                if str(row.get("emotion", "unknown")) not in {"unknown", ""}
            )
            evidence = [
                {
                    "event_at": str(row.get("event_at", "")),
                    "text": str(row.get("text_redacted", "")),
                    "stance": str(row.get("stance", "unknown")),
                    "position": str(row.get("position", "unknown")),
                    "confidence": round(float(row.get("confidence", 0) or 0), 3),
                    "sarcasm_flag": bool(row.get("sarcasm_flag", 0)),
                    "rationale": str(row.get("rationale", "") or ""),
                }
                for row in detail_rows[:3]
            ]
            message_count = int(summary["message_count"] or 0)
            bullish_count = int(summary["bullish_count"] or 0)
            bearish_count = int(summary["bearish_count"] or 0)
            profiles.append(
                {
                    "author_key": author_key,
                    "author_alias": str(summary["author_alias"]),
                    "message_count": message_count,
                    "bullish_count": bullish_count,
                    "bearish_count": bearish_count,
                    "mixed_count": int(summary["mixed_count"] or 0),
                    "directional_count": bullish_count + bearish_count,
                    "direction_score": round(
                        (bullish_count - bearish_count) / max(1, message_count), 4
                    ),
                    "avg_polarity": round(float(summary["avg_polarity"] or 0), 4),
                    "avg_confidence": round(float(summary["avg_confidence"] or 0), 4),
                    "active_days": int(summary["active_days"] or 0),
                    "last_event_at": str(summary["last_event_at"] or ""),
                    "stance_counts": dict(stance_counts),
                    "position_counts": dict(position_counts),
                    "target_counts": dict(target_counts),
                    "horizon_counts": dict(horizon_counts),
                    "emotion_counts": dict(emotion_counts),
                    "latest": evidence[0] if evidence else {},
                    "evidence": evidence,
                }
            )

        return select_contrasting_profiles(
            profiles,
            limit=limit,
            relevant_total=relevant_total,
        )

    def recent_analyses(
        self,
        owner_id: str,
        source_id: str | None = None,
        *,
        limit: int = 200,
        only_ambiguous: bool = False,
    ) -> list[dict[str, Any]]:
        where = ["m.owner_id = ?", "a.is_bot = 0"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        if only_ambiguous:
            where.append(
                "(a.confidence < 0.55 OR a.sarcasm_flag = 1 OR a.stance = 'mixed')"
            )
        rows = self.connection.execute(
            f"""
            SELECT m.id AS message_id, m.event_at, m.author_alias,
                   m.raw_author, m.text_redacted, m.raw_text, m.source_id,
                   a.forecast, a.position, a.emotion, a.target, a.horizon,
                   a.stance, a.polarity_score, a.confidence,
                   a.sarcasm_flag, a.sarcasm_confidence, a.is_relevant,
                   a.is_bot, a.is_quote, a.expression_types, a.rationale,
                   a.analyzer_version, a.ai_reviewed
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE {' AND '.join(where)}
            ORDER BY m.event_at DESC
            LIMIT ?
            """,
            args + [limit],
        ).fetchall()
        return [self._row_dict(row) for row in rows]

    def participant_transitions(
        self,
        owner_id: str,
        source_id: str | None,
        baseline_start: str,
        baseline_end: str,
        current_start: str,
        current_end: str,
    ) -> dict[str, Any]:
        where = ["m.owner_id = ?", "a.is_relevant = 1", "a.is_bot = 0"]
        args: list[Any] = [owner_id]
        if source_id:
            where.append("m.source_id = ?")
            args.append(source_id)
        rows = self.connection.execute(
            f"""
            SELECT m.author_key, m.author_alias, m.event_at, a.stance,
                   a.forecast, a.position, a.confidence
            FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE {' AND '.join(where)}
            ORDER BY m.event_at
            """,
            args,
        ).fetchall()
        baseline: dict[str, dict[str, Any]] = {}
        current: dict[str, dict[str, Any]] = {}
        for row in rows:
            day = str(row["event_at"])[:10]
            payload = {
                "author_key": row["author_key"],
                "author_alias": row["author_alias"],
                "day": day,
                "stance": row["stance"],
                "forecast": row["forecast"],
                "position": row["position"],
                "confidence": float(row["confidence"] or 0),
            }
            if baseline_start <= day <= baseline_end:
                baseline[row["author_key"]] = payload
            if current_start <= day <= current_end:
                current[row["author_key"]] = payload
        baseline_directional = {
            key: value
            for key, value in baseline.items()
            if value["stance"] in ("bearish", "skeptical")
        }
        reobserved = {
            key: value for key, value in current.items() if key in baseline_directional
        }
        converted = {
            key: value
            for key, value in reobserved.items()
            if value["stance"] in ("bullish", "euphoric")
        }
        rows_out: list[dict[str, Any]] = []
        for key, value in baseline_directional.items():
            latest = reobserved.get(key)
            rows_out.append(
                {
                    "author_alias": value["author_alias"],
                    "baseline_stance": value["stance"],
                    "current_stance": latest["stance"] if latest else "미관측",
                    "current_day": latest["day"] if latest else "",
                    "converted": bool(latest and latest["stance"] in ("bullish", "euphoric")),
                }
            )
        total = len(baseline_directional)
        observed = len(reobserved)
        return {
            "baseline_count": total,
            "reobserved_count": observed,
            "unobserved_count": total - observed,
            "converted_count": len(converted),
            "conversion_rate_all": len(converted) / total if total else 0.0,
            "conversion_rate_reobserved": len(converted) / observed if observed else 0.0,
            "rows": rows_out,
        }

    def get_message(self, owner_id: str, message_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT m.*, a.* FROM messages m
            JOIN analyses a ON a.message_id = m.id
            WHERE m.owner_id = ? AND m.id = ?
            """,
            (owner_id, message_id),
        ).fetchone()
        return self._row_dict(row) if row else None

    def update_analysis(
        self,
        owner_id: str,
        message_id: str,
        updates: dict[str, Any],
        *,
        reason: str = "",
        reviewed_by: str = "manual",
    ) -> bool:
        allowed = {
            "forecast",
            "position",
            "emotion",
            "target",
            "horizon",
            "stance",
            "polarity_score",
            "confidence",
            "sarcasm_flag",
            "sarcasm_confidence",
            "is_relevant",
            "expression_types",
            "rationale",
            "analyzer_version",
        }
        clean = {key: value for key, value in updates.items() if key in allowed}
        if not clean:
            return False
        before_row = self.connection.execute(
            """
            SELECT a.* FROM analyses a
            JOIN messages m ON m.id = a.message_id
            WHERE a.owner_id = ? AND a.message_id = ?
            """,
            (owner_id, message_id),
        ).fetchone()
        if not before_row:
            return False
        before = self._row_dict(before_row)
        assignments = []
        params: list[Any] = []
        for key, value in clean.items():
            if key == "expression_types" and isinstance(value, list):
                value = json.dumps(value, ensure_ascii=False)
            if isinstance(value, bool):
                value = int(value)
            assignments.append(f"{key} = ?")
            params.append(value)
        assignments.extend(["ai_reviewed = 1", "reviewed_at = ?", "reviewed_by = ?"])
        params.extend([UTC_NOW(), reviewed_by, owner_id, message_id])
        after_preview = dict(before)
        after_preview.update(clean)
        with self.connection:
            self.connection.execute(
                f"""
                UPDATE analyses SET {', '.join(assignments)}
                WHERE owner_id = ? AND message_id = ?
                """,
                params,
            )
            self.connection.execute(
                """
                INSERT INTO corrections
                (id, owner_id, message_id, before_json, after_json, reason,
                 created_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    owner_id,
                    message_id,
                    json.dumps(before, ensure_ascii=False, default=str),
                    json.dumps(after_preview, ensure_ascii=False, default=str),
                    reason,
                    UTC_NOW(),
                    reviewed_by,
                ),
            )
        return True

    def get_ai_usage(self, owner_id: str, month_key: str) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT * FROM ai_usage WHERE owner_id = ? AND month_key = ?",
            (owner_id, month_key),
        ).fetchone()
        if not row:
            return {
                "month_key": month_key,
                "owner_id": owner_id,
                "calls": 0,
                "estimated_cost_usd": 0.0,
            }
        return self._row_dict(row)

    def increment_ai_usage(
        self,
        owner_id: str,
        month_key: str,
        *,
        estimated_cost_usd: float = 0.0,
    ) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO ai_usage(month_key, owner_id, calls,
                                     estimated_cost_usd, updated_at)
                VALUES (?, ?, 1, ?, ?)
                ON CONFLICT(owner_id, month_key) DO UPDATE SET
                  calls = calls + 1,
                  estimated_cost_usd = estimated_cost_usd + excluded.estimated_cost_usd,
                  updated_at = excluded.updated_at
                """,
                (month_key, owner_id, estimated_cost_usd, UTC_NOW()),
            )

    def save_legacy_baseline(
        self,
        owner_id: str,
        payload: dict[str, Any],
        *,
        name: str = "V1 기준 데이터",
        source_file: str = "",
    ) -> dict[str, Any]:
        row = {
            "id": str(uuid.uuid4()),
            "owner_id": owner_id,
            "name": name,
            "source_file": source_file,
            "payload_json": json.dumps(payload, ensure_ascii=False, default=str),
            "imported_at": UTC_NOW(),
        }
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO legacy_baselines
                (id, owner_id, name, source_file, payload_json, imported_at)
                VALUES (:id, :owner_id, :name, :source_file,
                        :payload_json, :imported_at)
                """,
                row,
            )
        return row

    def all_rows(self, owner_id: str) -> dict[str, list[dict[str, Any]]]:
        tables = (
            "sources",
            "messages",
            "analyses",
            "uploads",
            "corrections",
            "ai_usage",
            "legacy_baselines",
            "deletion_log",
        )
        result: dict[str, list[dict[str, Any]]] = {}
        for table in tables:
            rows = self.connection.execute(
                f"SELECT * FROM {table} WHERE owner_id = ?", (owner_id,)
            ).fetchall()
            result[table] = [self._row_dict(row) for row in rows]
        return result

    def export_json(self, owner_id: str) -> str:
        payload = {
            "schema_version": 2,
            "exported_at": UTC_NOW(),
            "owner_id": owner_id,
            "tables": self.all_rows(owner_id),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    def export_csv(self, owner_id: str) -> str:
        rows = self.connection.execute(
            """
            SELECT m.event_at, s.name AS source_name, s.source_kind,
                   s.group_kind, m.author_alias, m.text_redacted,
                   a.forecast, a.position, a.emotion, a.target, a.horizon,
                   a.stance, a.polarity_score, a.confidence,
                   a.sarcasm_flag, a.is_relevant, a.rationale
            FROM messages m
            JOIN sources s ON s.id = m.source_id
            JOIN analyses a ON a.message_id = m.id
            WHERE m.owner_id = ?
            ORDER BY m.event_at
            """,
            (owner_id,),
        ).fetchall()
        output = io.StringIO()
        fieldnames = [
            "event_at",
            "source_name",
            "source_kind",
            "group_kind",
            "author_alias",
            "text_redacted",
            "forecast",
            "position",
            "emotion",
            "target",
            "horizon",
            "stance",
            "polarity_score",
            "confidence",
            "sarcasm_flag",
            "is_relevant",
            "rationale",
        ]
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows({key: row[key] for key in fieldnames} for row in rows)
        return output.getvalue()

    def restore_json(self, payload: dict[str, Any], owner_id: str) -> dict[str, int]:
        tables = payload.get("tables", payload)
        counts = {"sources": 0, "messages": 0, "analyses": 0, "uploads": 0}
        source_rows = tables.get("sources", [])
        with self.connection:
            for row in source_rows:
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO sources
                    (id, owner_id, name, source_kind, group_kind,
                     consent_confirmed, created_at)
                    VALUES (:id, :owner_id, :name, :source_kind, :group_kind,
                            :consent_confirmed, :created_at)
                    """,
                    row,
                )
                counts["sources"] += 1

            for row in tables.get("messages", []):
                if row.get("owner_id") != owner_id:
                    continue
                row = {
                    "upload_id": None,
                    **row,
                }
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO messages
                    (id, owner_id, source_id, upload_id, event_at, author_alias, author_key,
                     text_redacted, raw_author, raw_text, content_key,
                     occurrence_index, created_at)
                    VALUES (:id, :owner_id, :source_id, :upload_id, :event_at, :author_alias,
                            :author_key, :text_redacted, :raw_author, :raw_text,
                            :content_key, :occurrence_index, :created_at)
                    """,
                    row,
                )
                counts["messages"] += 1

            for row in tables.get("analyses", []):
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO analyses
                    (id, message_id, owner_id, source_id, forecast, position,
                     emotion, target, horizon, stance, polarity_score, confidence,
                     sarcasm_flag, sarcasm_confidence, is_relevant, is_bot,
                     is_quote, expression_types, rationale, analyzer_version,
                     ai_reviewed, reviewed_at, reviewed_by, created_at)
                    VALUES (:id, :message_id, :owner_id, :source_id, :forecast,
                            :position, :emotion, :target, :horizon, :stance,
                            :polarity_score, :confidence, :sarcasm_flag,
                            :sarcasm_confidence, :is_relevant, :is_bot,
                            :is_quote, :expression_types, :rationale,
                            :analyzer_version, :ai_reviewed, :reviewed_at,
                            :reviewed_by, :created_at)
                    """,
                    row,
                )
                counts["analyses"] += 1

            for row in tables.get("corrections", []):
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO corrections
                    (id, owner_id, message_id, before_json, after_json, reason,
                     created_at, created_by)
                    VALUES (:id, :owner_id, :message_id, :before_json,
                            :after_json, :reason, :created_at, :created_by)
                    """,
                    row,
                )

            for row in tables.get("uploads", []):
                if row.get("owner_id") != owner_id:
                    continue
                row = {
                    "chat_start": None,
                    "chat_end": None,
                    "store_original": 0,
                    **row,
                }
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO uploads
                    (id, owner_id, source_id, file_name, file_hash, total_rows,
                     inserted_rows, skipped_rows, parser_version, created_at,
                     chat_start, chat_end, store_original)
                    VALUES (:id, :owner_id, :source_id, :file_name, :file_hash,
                            :total_rows, :inserted_rows, :skipped_rows,
                            :parser_version, :created_at, :chat_start, :chat_end,
                            :store_original)
                    """,
                    row,
                )
                counts["uploads"] += 1
            for row in tables.get("ai_usage", []):
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT INTO ai_usage
                    (month_key, owner_id, calls, estimated_cost_usd, updated_at)
                    VALUES (:month_key, :owner_id, :calls,
                            :estimated_cost_usd, :updated_at)
                    ON CONFLICT(owner_id, month_key) DO UPDATE SET
                      calls = excluded.calls,
                      estimated_cost_usd = excluded.estimated_cost_usd,
                      updated_at = excluded.updated_at
                    """,
                    row,
                )
            for row in tables.get("legacy_baselines", []):
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO legacy_baselines
                    (id, owner_id, name, source_file, payload_json, imported_at)
                    VALUES (:id, :owner_id, :name, :source_file,
                            :payload_json, :imported_at)
                    """,
                    row,
                )
            for row in tables.get("deletion_log", []):
                if row.get("owner_id") != owner_id:
                    continue
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO deletion_log
                    (id, owner_id, requested_at, criterion, start_date, end_date,
                     source_id, upload_id, message_count, analysis_count,
                     correction_count, upload_count, remove_upload_logs, status,
                     completed_at, error)
                    VALUES (:id, :owner_id, :requested_at, :criterion, :start_date,
                            :end_date, :source_id, :upload_id, :message_count,
                            :analysis_count, :correction_count, :upload_count,
                            :remove_upload_logs, :status, :completed_at, :error)
                    """,
                    row,
                )
        return counts


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
