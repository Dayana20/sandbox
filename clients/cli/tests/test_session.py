import stat
from pathlib import Path

from documentagent.session import FileStore, MemoryStore, Session


def test_file_store_round_trip_and_is_private(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "sessions.json")
    store.save("http://api.test", Session(token="t1", email="a@example.test"))

    assert store.load("http://api.test") == {"token": "t1", "email": "a@example.test"}
    assert store.load("http://other.test") is None
    assert stat.S_IMODE((tmp_path / "sessions.json").stat().st_mode) == 0o600

    store.clear("http://api.test")
    assert store.load("http://api.test") is None


def test_file_store_ignores_a_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "sessions.json"
    path.write_text("{not json")
    assert FileStore(path).load("http://api.test") is None


def test_memory_store() -> None:
    store = MemoryStore()
    store.save("u", Session(token="t", email=""))
    store.clear("u")
    assert store.load("u") is None
