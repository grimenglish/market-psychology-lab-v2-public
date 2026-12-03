from __future__ import annotations

from typing import Any


def migrate_v1_payload(
    repository: Any,
    owner_id: str,
    payload: dict[str, Any],
    *,
    source_file: str = "",
) -> dict[str, Any]:
    """Migrate either a V2 backup or an unknown V1 baseline safely.

    V1 files produced by the earlier HTML program did not have one stable
    schema. A V2-shaped backup is restored into live tables. Other JSON is
    preserved as a legacy baseline so no historical counts are silently
    discarded; it can be mapped later after inspecting its keys.
    """

    if isinstance(payload.get("tables"), dict) and (
        "messages" in payload["tables"] or "sources" in payload["tables"]
    ):
        return {
            "mode": "v2_restore",
            "result": repository.restore_json(payload, owner_id),
        }
    row = repository.save_legacy_baseline(
        owner_id,
        payload,
        name="V1 기준 데이터",
        source_file=source_file,
    )
    return {
        "mode": "legacy_preserved",
        "id": row["id"],
        "message": "V1 JSON 구조를 확인할 수 없어 원본을 보존했습니다.",
    }
