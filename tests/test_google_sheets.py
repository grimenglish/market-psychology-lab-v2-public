from __future__ import annotations

from market_psychology.google_sheets import GoogleSheetsRepository


class EmptyRemoteClient:
    def read_records(self, _name: str) -> list[dict[str, str]]:
        return []


class TrackingLocal:
    def __init__(self) -> None:
        self.restore_called = False

    def restore_json(self, _payload: dict, _owner_id: str) -> None:
        self.restore_called = True


def test_empty_remote_does_not_overwrite_local_cache() -> None:
    repository = object.__new__(GoogleSheetsRepository)
    repository.owner_id = "local-user"
    repository.client = EmptyRemoteClient()
    repository.local = TrackingLocal()
    repository.last_error = "stale error"

    repository.sync_from_remote()

    assert repository.last_error is None
    assert repository.local.restore_called is False
