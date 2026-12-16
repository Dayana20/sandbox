"""The same recovery rules on the real agent_runs table (SQLite), and database errors as StoreUnavailable."""

from datetime import datetime, timedelta, timezone

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, update  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db.models import AgentRun, Base  # noqa: E402
from services.agent.service import INTERRUPTED_ANSWERS, cancel_run, get_run, run_id_for  # noqa: E402
from tests.agent.fakes import FakeApi  # noqa: E402
from services.agent.store import SqlRunStore, StoredRun, StoreUnavailable  # noqa: E402


def store_for(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'agent.db'}")
    Base.metadata.create_all(engine)
    return SqlRunStore(sessionmaker(bind=engine, expire_on_commit=False)), engine


def running(run_id="run_1"):
    return StoredRun(id=run_id, user_id="alice", status="running", stop_reason="", messages=[], trace=[],
                     proposal_id=None, workflow_ids=[], tool_calls=0, model="fake", prompt_version="",
                     tool_version="", input_tokens=0, output_tokens=0)


def age(engine, run_id, seconds):
    with engine.begin() as connection:
        connection.execute(update(AgentRun).where(AgentRun.id == run_id)
                           .values(updated_at=datetime.now(timezone.utc) - timedelta(seconds=seconds)))


def test_a_stale_row_is_settled_once_and_a_fresh_one_is_not(tmp_path):
    store, engine = store_for(tmp_path)
    store.save(running("run_old"))
    store.save(running("run_new"))
    age(engine, "run_old", 600)
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=150)

    assert store.stale_running(cutoff) == ["run_old"]
    assert store.interrupt_if_stale("run_old", cutoff, INTERRUPTED_ANSWERS) is True
    assert store.interrupt_if_stale("run_old", cutoff, INTERRUPTED_ANSWERS) is False
    assert store.interrupt_if_stale("run_new", cutoff, INTERRUPTED_ANSWERS) is False

    settled = store.get("run_old", "alice")
    assert settled.status == "interrupted" and settled.stop_reason == "interrupted"
    assert settled.messages[-1]["text"].startswith("This run was interrupted")
    assert store.get("run_new", "alice").status == "running"


def test_a_requested_cancel_settles_as_cancelled(tmp_path):
    store, engine = store_for(tmp_path)
    store.save(running())
    store.request_cancel("run_1", "alice")
    age(engine, "run_1", 600)

    store.interrupt_if_stale("run_1", datetime.now(timezone.utc) - timedelta(seconds=150), INTERRUPTED_ANSWERS)

    assert store.get("run_1", "alice").status == "cancelled"


def test_an_unreachable_database_is_store_unavailable_and_its_url_is_not_logged(tmp_path, caplog):
    secret_path = tmp_path / "no-such-dir" / "secret-agent.db"
    store = SqlRunStore(sessionmaker(bind=create_engine(f"sqlite:///{secret_path}")))

    for call in (lambda: store.get("run_1", "alice"), lambda: store.save(running()),
                 lambda: store.cancel_requested("run_1"),
                 lambda: store.stale_running(datetime.now(timezone.utc))):
        with pytest.raises(StoreUnavailable):
            call()
    assert "secret-agent" not in caplog.text


def updated_at(engine, run_id):
    with engine.connect() as connection:
        return connection.execute(sqlalchemy.select(AgentRun.updated_at).where(AgentRun.id == run_id)).scalar_one()


def test_cancelling_a_stuck_run_settles_it_and_does_not_make_it_look_alive(tmp_path):
    # Review finding: request_cancel() refreshed updated_at (onupdate), so a
    # stuck run became "fresh" and stayed running for ever.
    store, engine = store_for(tmp_path)
    run_id = run_id_for("alice", "job-1")
    store.save(running(run_id))
    age(engine, run_id, 600)
    before = updated_at(engine, run_id)

    store.request_cancel(run_id, "alice")
    assert updated_at(engine, run_id) == before

    cancelled = cancel_run(store, FakeApi(), run_id, timedelta(seconds=150))
    assert cancelled["status"] == "cancelled"
    assert get_run(store, FakeApi(), run_id, timedelta(seconds=150))["status"] == "cancelled"


def test_a_heartbeat_keeps_a_working_run_from_being_settled(tmp_path):
    store, engine = store_for(tmp_path)
    store.save(running())
    age(engine, "run_1", 600)

    assert store.heartbeat("run_1") is False  # alive, and no cancel asked
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=150)
    assert store.interrupt_if_stale("run_1", cutoff, INTERRUPTED_ANSWERS) is False
    assert store.get("run_1", "alice").status == "running"


def test_a_late_save_does_not_overwrite_an_interrupted_row(tmp_path):
    store, engine = store_for(tmp_path)
    run = running()
    store.save(run)
    age(engine, "run_1", 600)
    store.interrupt_if_stale("run_1", datetime.now(timezone.utc) - timedelta(seconds=150), INTERRUPTED_ANSWERS)

    run.status, run.stop_reason = "completed", "answered"
    assert store.save(run) is False
    assert store.get("run_1", "alice").status == "interrupted"


def test_a_heartbeat_stops_a_run_that_was_settled_or_is_gone(tmp_path):
    store, engine = store_for(tmp_path)
    store.save(running())
    age(engine, "run_1", 600)
    store.interrupt_if_stale("run_1", datetime.now(timezone.utc) - timedelta(seconds=150), INTERRUPTED_ANSWERS)
    settled_at = store.get("run_1", "alice").updated_at

    assert store.heartbeat("run_1") is True  # no cancel was asked, but the run is no longer running
    assert store.get("run_1", "alice").updated_at == settled_at
    assert store.heartbeat("run_missing") is True
