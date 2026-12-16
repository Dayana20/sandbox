"""The load test's arithmetic and verdicts, without any server."""

import time

from scripts.observability import load_test
from scripts.observability.load_test import Call, Runner, Sampler, Task


def test_percentile_uses_nearest_rank():
    values = list(range(1, 101))
    assert load_test.percentile(values, 0.5) == 50
    assert load_test.percentile(values, 0.95) == 95
    assert load_test.percentile(values, 0.99) == 99
    assert load_test.percentile([], 0.95) is None


def test_verdicts_flag_small_samples_and_missing_data():
    assert load_test.judge(400, 500, 200, 100) == "pass"
    assert load_test.judge(600, 500, 200, 100) == "FAIL"
    assert load_test.judge(400, 500, 10, 100).startswith("pass (only 10 samples")
    assert load_test.judge(None, 500, 0, 100) == "no data"
    assert load_test.judge(0.97, 0.95, 30, 20, lower_is_better=False) == "pass"


def test_only_loopback_is_allowed_by_default():
    assert load_test.loopback("http://127.0.0.1:8000")
    assert load_test.loopback("http://localhost:8001")
    assert not load_test.loopback("https://129.80.227.209")


def test_report_counts_rejections_failures_and_leaks_honestly():
    runner = Runner("http://127.0.0.1:8000", "http://127.0.0.1:8001", 5)
    now = time.monotonic()
    runner.calls = [Call("ordinary", "GET /v1/whoami", now, now, 20, 200) for _ in range(98)]
    runner.calls += [Call("ordinary", "GET /v1/whoami", now, now, 30000, None, "ReadTimeout"),
                     Call("ordinary", "GET /v1/whoami", now, now, 40, 500)]
    runner.tasks = [Task("u0", "LTA", 900, 201, "completed", True, isolation_checked=True) for _ in range(18)]
    runner.tasks += [Task("u1", "LTB", 15, 429, None, False, ["run not accepted (429)"]),
                     Task("u1", "LTC", 900, 201, "completed", False, ["wrong project in the workflow"],
                          isolation_checked=True, isolation_ok=False)]
    meta = {"scenario": "expected", "commit": "abc", "date": "d", "environment": "local", "provider_mode": "fake",
            "model_mode": "scripted", "elapsed_seconds": 100, "duration": 100, "api_rps": 1, "tasks_per_min": 12,
            "users": 2}

    data, text = load_test.report(meta, runner, {}, Sampler([]), {})

    counts = data["counts"]
    assert counts["api_attempted"] == 100
    assert counts["api_unexpected_errors"] == 1 and counts["api_no_answer"] == 1
    assert counts["tasks_rejected_overloaded"] == 1
    assert counts["tasks_completed_correctly"] == 18
    assert counts["isolation_failures"] == 1
    rows = {row["indicator"]: row for row in data["slo_results"]}
    assert rows["Unexpected API failures (5xx + no answer)"]["measured"] == 2.0
    assert rows["Unexpected API failures (5xx + no answer)"]["result"] == "FAIL"
    # 18 of 20 attempted (the rejected one counts against it): 90 %
    assert rows["Correctly completed tasks"]["measured"] == 90.0
    assert rows["Cross-user leaks and duplicate runs"]["result"] == "FAIL"
    assert "| Ordinary API p95 |" in text


def test_the_limitations_name_the_environment_that_was_tested():
    runner = Runner("http://127.0.0.1:8000", "http://127.0.0.1:8001", 5)
    meta = {"scenario": "expected", "commit": "abc", "date": "d", "environment": "disposable OCI VM",
            "provider_mode": "fake", "model_mode": "scripted", "elapsed_seconds": 100, "duration": 100,
            "api_rps": 1, "tasks_per_min": 12, "users": 2}

    _, text = load_test.report(meta, runner, {}, Sampler([]), {})
    _, local = load_test.report({**meta, "environment": "local"}, runner, {}, Sampler([]), {})

    assert "Environment: disposable OCI VM" in text
    assert "does not measure the OCI VM" not in text
    assert "does not measure the OCI VM" in local
