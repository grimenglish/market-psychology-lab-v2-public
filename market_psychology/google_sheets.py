from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .storage import IngestResult, SQLiteRepository


SHEET_HEADERS: dict[str, list[str]] = {
    "Sources": [
        "id",
        "owner_id",
        "name",
        "source_kind",
        "group_kind",
        "consent_confirmed",
        "created_at",
    ],
    "Messages": [
        "id",
        "owner_id",
        "source_id",
        "event_at",
        "author_alias",
        "author_key",
        "text_redacted",
        "raw_author",
        "raw_text",
        "content_key",
        "occurrence_index",
        "created_at",
        "upload_id",
    ],
    "Analyses": [
        "id",
        "message_id",
        "owner_id",
        "source_id",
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
        "is_bot",
        "is_quote",
        "expression_types",
        "rationale",
        "analyzer_version",
        "ai_reviewed",
        "reviewed_at",
        "reviewed_by",
        "created_at",
    ],
    "Uploads": [
        "id",
        "owner_id",
        "source_id",
        "file_name",
        "file_hash",
        "total_rows",
        "inserted_rows",
        "skipped_rows",
        "parser_version",
        "created_at",
        "chat_start",
        "chat_end",
        "store_original",
    ],
    "Corrections": [
        "id",
        "owner_id",
        "message_id",
        "before_json",
        "after_json",
        "reason",
        "created_at",
        "created_by",
    ],
    "AI_Usage": [
        "month_key",
        "owner_id",
        "calls",
        "estimated_cost_usd",
        "updated_at",
    ],
    "Deletion_Log": [
        "id",
        "owner_id",
        "requested_at",
        "criterion",
        "start_date",
        "end_date",
        "source_id",
        "upload_id",
        "message_count",
        "analysis_count",
        "correction_count",
        "upload_count",
        "remove_upload_logs",
        "status",
        "completed_at",
        "error",
    ],
}


class GoogleSheetsClient:
    """Small gspread wrapper with a fixed, auditable tab layout."""

    def __init__(
        self,
        spreadsheet_id: str,
        credentials: dict[str, Any] | str,
    ) -> None:
        try:
            import gspread
        except ImportError as exc:
            raise RuntimeError(
                "Google Sheets 연결에는 gspread와 google-auth가 필요합니다."
            ) from exc

        self.gspread = gspread
        self.spreadsheet_id = spreadsheet_id
        self.credentials = credentials
        self.gc = self._authorize(credentials)
        self.spreadsheet = self.gc.open_by_key(spreadsheet_id)
        self._worksheets: dict[str, Any] = {}

    @staticmethod
    def _authorize(credentials: dict[str, Any] | str) -> Any:
        import gspread

        if isinstance(credentials, str):
            candidate = credentials.strip()
            if Path(candidate).exists():
                return gspread.service_account(filename=candidate)
            credentials = json.loads(candidate)
        if not isinstance(credentials, dict):
            credentials = dict(credentials)

        try:
            from google.oauth2.service_account import Credentials

            # The current repository uses the Sheets API only.  Requesting
            # Drive and Sheets scopes together makes some gspread versions
            # return a misleading 404 for a directly shared spreadsheet.
            # Keep Drive API enabled for a future backup adapter, but use the
            # narrowest scope required by this repository.
            scopes = [
                "https://www.googleapis.com/auth/spreadsheets",
            ]
            auth = Credentials.from_service_account_info(credentials, scopes=scopes)
            return gspread.authorize(auth)
        except Exception:
            # Kept as a fallback for older gspread versions.
            return gspread.service_account_from_dict(credentials)

    def worksheet(self, name: str) -> Any:
        if name in self._worksheets:
            return self._worksheets[name]
        try:
            sheet = self.spreadsheet.worksheet(name)
        except self.gspread.WorksheetNotFound:
            sheet = self.spreadsheet.add_worksheet(
                title=name, rows=max(1000, len(SHEET_HEADERS.get(name, [])) + 10), cols=30
            )
        self._worksheets[name] = sheet
        return sheet

    def ensure_layout(self) -> None:
        for name, headers in SHEET_HEADERS.items():
            sheet = self.worksheet(name)
            existing = sheet.row_values(1)
            if existing[: len(headers)] != headers:
                sheet.update("A1", [headers], value_input_option="RAW")
        readme = self.worksheet("README")
        if not readme.row_values(1):
            readme.update(
                "A1",
                [
                    [
                        "Market Psychology Lab V2",
                        "Google Sheets 저장소",
                        "원문 저장은 기본 비활성화",
                        "Messages.content_key가 중복 식별 키",
                    ]
                ],
                value_input_option="RAW",
            )

    def read_records(self, name: str) -> list[dict[str, Any]]:
        sheet = self.worksheet(name)
        values = sheet.get_all_values()
        if not values:
            return []
        headers = values[0]
        return [
            {header: row[index] if index < len(row) else "" for index, header in enumerate(headers)}
            for row in values[1:]
            if any(cell != "" for cell in row)
        ]

    def append_records(self, name: str, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        sheet = self.worksheet(name)
        headers = SHEET_HEADERS[name]
        rows = [
            ["" if record.get(header) is None else str(record.get(header, "")) for header in headers]
            for record in records
        ]
        for start in range(0, len(rows), 500):
            sheet.append_rows(
                rows[start : start + 500],
                value_input_option="USER_ENTERED",
                insert_data_option="INSERT_ROWS",
            )

    def delete_records(
        self,
        name: str,
        keys: set[str] | list[str],
        *,
        key_field: str = "id",
    ) -> int:
        """Delete matching data rows in contiguous Google Sheets batches."""

        target = {str(value) for value in keys if str(value)}
        if not target:
            return 0
        sheet = self.worksheet(name)
        values = sheet.get_all_values()
        if not values:
            return 0
        headers = values[0]
        if key_field not in headers:
            return 0
        key_index = headers.index(key_field)
        row_numbers = [
            index
            for index, row in enumerate(values[1:], start=2)
            if key_index < len(row) and str(row[key_index]) in target
        ]
        if not row_numbers:
            return 0

        # Sheets expects zero-based, end-exclusive row ranges. Grouping rows
        # keeps a bulk delete to one request even for the large message tab.
        groups: list[tuple[int, int]] = []
        start = previous = row_numbers[0]
        for row_number in row_numbers[1:]:
            if row_number == previous + 1:
                previous = row_number
                continue
            groups.append((start, previous))
            start = previous = row_number
        groups.append((start, previous))
        requests = [
            {
                "deleteDimension": {
                    "range": {
                        "sheetId": sheet.id,
                        "dimension": "ROWS",
                        "startIndex": start - 1,
                        "endIndex": end,
                    }
                }
            }
            for start, end in reversed(groups)
        ]
        self.spreadsheet.batch_update({"requests": requests})
        return len(row_numbers)

    def upsert_record(
        self,
        name: str,
        record: dict[str, Any],
        *,
        key_fields: tuple[str, ...],
    ) -> None:
        sheet = self.worksheet(name)
        headers = SHEET_HEADERS[name]
        values = sheet.get_all_values()
        row_number: int | None = None
        for index, row in enumerate(values[1:], start=2):
            candidate = {
                header: row[position] if position < len(row) else ""
                for position, header in enumerate(headers)
            }
            if all(
                str(candidate.get(key, "")) == str(record.get(key, ""))
                for key in key_fields
            ):
                row_number = index
                break
        values_row = [
            "" if record.get(header) is None else str(record.get(header, ""))
            for header in headers
        ]
        if row_number is None:
            sheet.append_rows(
                [values_row],
                value_input_option="USER_ENTERED",
                insert_data_option="INSERT_ROWS",
            )
        else:
            end_column = chr(ord("A") + len(headers) - 1)
            sheet.update(
                f"A{row_number}:{end_column}{row_number}",
                [values_row],
                value_input_option="USER_ENTERED",
            )


def _coerce_row(name: str, row: dict[str, Any]) -> dict[str, Any]:
    int_fields = {
        "consent_confirmed",
        "occurrence_index",
        "total_rows",
        "inserted_rows",
        "skipped_rows",
        "sarcasm_flag",
        "is_relevant",
        "is_bot",
        "is_quote",
        "ai_reviewed",
        "calls",
        "store_original",
        "remove_upload_logs",
    }
    float_fields = {"polarity_score", "confidence", "sarcasm_confidence", "estimated_cost_usd"}
    result = dict(row)
    for key in int_fields:
        if key in result:
            try:
                result[key] = int(float(result[key] or 0))
            except (TypeError, ValueError):
                result[key] = 0
    for key in float_fields:
        if key in result:
            try:
                result[key] = float(result[key] or 0)
            except (TypeError, ValueError):
                result[key] = 0.0
    return result


class GoogleSheetsRepository:
    """Google Sheets-backed repository with a local SQLite cache.

    Google Sheets has no database-style row-level security. The application
    therefore uses one private spreadsheet per owner by default and still
    writes owner_id to every row. Sharing one spreadsheet between users is not
    treated as equivalent to RLS.
    """

    def __init__(
        self,
        owner_id: str,
        spreadsheet_id: str,
        credentials: dict[str, Any] | str,
        *,
        cache_path: str | Path = "data/market_psychology.db",
        pseudonym_secret: str | None = None,
    ) -> None:
        self.owner_id = owner_id
        self.local = SQLiteRepository(
            cache_path, pseudonym_secret=pseudonym_secret
        )
        self.client = GoogleSheetsClient(spreadsheet_id, credentials)
        self.last_error: str | None = None
        self.client.ensure_layout()
        self.sync_from_remote()
        self.push_missing_local()

    def close(self) -> None:
        self.local.close()

    @property
    def connected(self) -> bool:
        return self.last_error is None

    def status(self) -> dict[str, Any]:
        return {
            "backend": "Google Sheets",
            "connected": self.connected,
            "spreadsheet_id": self.client.spreadsheet_id,
            "error": self.last_error,
        }

    def sync_from_remote(self) -> None:
        try:
            tables = {
                "sources": [
                    _coerce_row("Sources", row)
                    for row in self.client.read_records("Sources")
                ],
                "messages": [
                    _coerce_row("Messages", row)
                    for row in self.client.read_records("Messages")
                ],
                "analyses": [
                    _coerce_row("Analyses", row)
                    for row in self.client.read_records("Analyses")
                ],
                "uploads": [
                    _coerce_row("Uploads", row)
                    for row in self.client.read_records("Uploads")
                ],
                "corrections": [
                    _coerce_row("Corrections", row)
                    for row in self.client.read_records("Corrections")
                ],
                "ai_usage": [
                    _coerce_row("AI_Usage", row)
                    for row in self.client.read_records("AI_Usage")
                ],
                "deletion_log": [
                    _coerce_row("Deletion_Log", row)
                    for row in self.client.read_records("Deletion_Log")
                ],
            }

            # A freshly created Google Sheet contains headers but no owner
            # rows.  Restoring that empty snapshot would erase a populated
            # local cache before ``push_missing_local`` gets a chance to
            # migrate it.  Treat an empty/foreign-owner snapshot as a first
            # connection instead; the local cache is then uploaded below.
            has_owner_rows = any(
                str(row.get("owner_id", "")) == self.owner_id
                for rows in tables.values()
                for row in rows
            )
            if not has_owner_rows:
                self.last_error = None
                return

            self.local.restore_json({"tables": tables}, self.owner_id)
            self.last_error = None
        except Exception as exc:
            self.last_error = f"Google Sheets 읽기 실패: {exc}"

    def push_missing_local(self) -> None:
        try:
            local_rows = self.local.all_rows(self.owner_id)
            for table, tab_name in (
                ("sources", "Sources"),
                ("messages", "Messages"),
                ("analyses", "Analyses"),
                ("uploads", "Uploads"),
                ("corrections", "Corrections"),
                ("ai_usage", "AI_Usage"),
                ("deletion_log", "Deletion_Log"),
            ):
                remote_rows = self.client.read_records(tab_name)
                id_field = "month_key" if table == "ai_usage" else "id"
                remote_ids = {
                    str(row.get(id_field, ""))
                    for row in remote_rows
                    if str(row.get("owner_id", self.owner_id)) == self.owner_id
                }
                missing = [
                    row
                    for row in local_rows.get(table, [])
                    if str(row.get(id_field, "")) not in remote_ids
                ]
                self.client.append_records(tab_name, missing)
            self.last_error = None
        except Exception as exc:
            self.last_error = f"Google Sheets 동기화 실패: {exc}"

    def ensure_source(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        source = self.local.ensure_source(*args, **kwargs)
        try:
            remote_ids = {
                str(row.get("id", "")) for row in self.client.read_records("Sources")
            }
            if str(source["id"]) not in remote_ids:
                self.client.append_records("Sources", [source])
            self.last_error = None
        except Exception as exc:
            self.last_error = f"Sources 기록 실패: {exc}"
        return source

    def list_sources(self, owner_id: str) -> list[dict[str, Any]]:
        return self.local.list_sources(owner_id)

    def list_uploads(
        self,
        owner_id: str,
        source_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read upload history from the local cache after remote sync."""
        return self.local.list_uploads(owner_id, source_id=source_id)

    def list_deletion_logs(
        self, owner_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        return self.local.list_deletion_logs(owner_id, limit=limit)

    def ingest(self, *args: Any, **kwargs: Any) -> IngestResult:
        result = self.local.ingest(*args, **kwargs)
        try:
            self.client.append_records("Messages", result.new_message_rows)
            self.client.append_records("Analyses", result.new_analysis_rows)
            self.client.append_records("Uploads", [result.upload_row])
            self.last_error = None
        except Exception as exc:
            # Local data remains available and can be retried from settings.
            self.last_error = f"Google Sheets 기록 실패: {exc}"
        return result

    def delete_by_plan(
        self,
        owner_id: str,
        plan: dict[str, Any],
        *,
        remove_upload_logs: bool = False,
    ) -> dict[str, Any]:
        """Delete remote rows first, then commit the same deletion locally."""

        if owner_id != self.owner_id:
            raise PermissionError("삭제 요청의 owner_id가 현재 사용자와 다릅니다.")
        message_ids = {str(value) for value in plan.get("message_ids", [])}
        upload_ids = {str(value) for value in plan.get("upload_ids", [])}
        try:
            # Delete dependent rows before messages so the remote operation
            # mirrors SQLite's ON DELETE CASCADE behavior.
            self.client.delete_records(
                "Corrections", message_ids, key_field="message_id"
            )
            self.client.delete_records("Analyses", message_ids, key_field="message_id")
            self.client.delete_records("Messages", message_ids, key_field="id")
            if remove_upload_logs:
                self.client.delete_records("Uploads", upload_ids, key_field="id")

            result = self.local.delete_by_plan(
                owner_id,
                plan,
                remove_upload_logs=remove_upload_logs,
            )
            self.client.append_records("Deletion_Log", [result["deletion_log"]])
            self.last_error = None
            return result
        except Exception as exc:
            self.last_error = f"Google Sheets 삭제 실패: {exc}"
            raise RuntimeError(self.last_error) from exc

    def increment_ai_usage(
        self,
        owner_id: str,
        month_key: str,
        *,
        estimated_cost_usd: float = 0.0,
    ) -> None:
        self.local.increment_ai_usage(
            owner_id, month_key, estimated_cost_usd=estimated_cost_usd
        )
        try:
            row = self.local.get_ai_usage(owner_id, month_key)
            self.client.upsert_record(
                "AI_Usage",
                row,
                key_fields=("owner_id", "month_key"),
            )
            self.last_error = None
        except Exception as exc:
            self.last_error = f"AI 사용량 기록 실패: {exc}"

    def sync(self) -> None:
        self.sync_from_remote()
        self.push_missing_local()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.local, name)
