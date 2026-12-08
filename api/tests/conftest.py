import pytest


@pytest.fixture(autouse=True)
def _isolated_run_state(tmp_path, monkeypatch):
    """Every test gets its own SQLite file and no background worker."""
    monkeypatch.setenv("CABINET_DB", str(tmp_path / "planner.db"))
    monkeypatch.setenv("CABINET_INPROCESS_WORKER", "0")
    monkeypatch.setenv("CABINET_DRAFTER", "rules")
