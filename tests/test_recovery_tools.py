"""The arithmetic and the invariants behind the Phase 3 recovery evidence (scripts/recovery)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts" / "recovery"))

import downtime  # type: ignore[import-not-found]  # noqa: E402
import snapshot  # type: ignore[import-not-found]  # noqa: E402


def samples(pattern: str, interval: float = 0.5) -> list[tuple[float, bool]]:
    return [(100 + i * interval, ch == "+") for i, ch in enumerate(pattern)]


def test_an_outage_is_the_run_of_failed_samples_with_a_lower_and_an_upper_bound():
    found = downtime.outages(samples("++---+++"))
    assert len(found) == 1
    assert found[0].observed == 1.0 and found[0].upper_bound == 2.0 and found[0].failed_samples == 3


def test_separate_outages_and_open_ended_ones_are_kept_apart():
    found = downtime.outages(samples("+-+--"))
    assert [o.failed_samples for o in found] == [1, 2]
    assert found[0].upper_bound == 1.0 and found[1].upper_bound is None   # never came back inside the window
    assert downtime.outages(samples("++++")) == []


def test_a_window_limits_what_is_counted_and_the_vm_columns_are_read_by_name():
    summary = downtime.summarize(samples("+--++--+"), window=(101.5, 103.0))
    assert summary["samples"] == 4 and summary["failed"] == 2 and summary["longest_observed_s"] == 0.5
    lines = ["10.0 200 503 200 503", "10.4 000 000 200 000", "10.8 200 200 200 200"]
    assert [ok for _, ok in downtime.parse_vm(lines, "api_live")] == [True, False, True]
    assert [ok for _, ok in downtime.parse_vm(lines, "agent_live")] == [True, True, True]
    assert [ok for _, ok in downtime.parse_vm(lines, "api_ready")] == [False, False, True]


def state(image: str = "sha256:b", status: str = "succeeded", restored: bool = False, oom: str = "false") -> dict:
    release = {"current_matches_known_good": status in ("succeeded", "restored_known_good"), "compatibility_id": "c"}
    containers = {name: {"state": "running", "health": "healthy", "memory_limit": 1, "pids_limit": 1, "image_id": image}
                  for name in ("document-storage-api", "document-storage-agent")}
    containers["document-storage-db"] = {"state": "running", "health": "healthy", "memory_limit": 1, "pids_limit": 1, "image_id": "sha256:db"}
    table = {"at_or_before_t0": {"rows": 3, "md5": "m"}, "canary": {"rows": 1, "md5": "k"}, "rows_now": 3}
    return {"database": {"revision": "0006", "tables": ["users"], "per_table": {"users": table}}, "containers": containers, "release": release}


def test_the_invariants_accept_an_unchanged_state_and_name_each_kind_of_change():
    base = state()
    assert snapshot.compare(base, state()) == []
    assert snapshot.compare(base, state(image="sha256:other"))                       # another image without a release change
    assert snapshot.compare(base, state(image="sha256:other"), release_changed=True) == []
    changed = state()
    changed["database"]["per_table"]["users"]["at_or_before_t0"]["md5"] = "different"
    assert any("rows that existed at the baseline changed" in p for p in snapshot.compare(base, changed))
    changed = state()
    changed["database"]["per_table"]["users"]["canary"]["md5"] = "different"
    assert any("canary" in p for p in snapshot.compare(base, changed))
    broken = state()
    broken["containers"]["document-storage-api"]["health"] = "unhealthy"
    assert any("not running and healthy" in p for p in snapshot.compare(base, broken))
    assert any("does not name the known-good release" in p for p in snapshot.compare(base, state(status="failed")))
    assert snapshot.compare(base, state(status="restored_known_good")) == []        # a rolled-back host is a valid state
