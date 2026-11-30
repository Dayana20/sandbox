"""Alert rules: fire on real trouble, clear on recovery, and never treat missing data as recovery."""

from scripts.observability import alerts, promtext
from scripts.observability.alerts import Evaluator, Probe

RULES = {rule.name: rule for rule in alerts.RULES}


def api_metrics(total: int, errors: int, failed_runs: int = 0, provider_errors: int = 0) -> dict:
    return promtext.parse(
        f'docstore_api_requests_total{{route="/v1/whoami",method="GET",kind="ordinary",status_class="2xx"}} {total - errors}\n'
        f'docstore_api_requests_total{{route="/v1/whoami",method="GET",kind="ordinary",status_class="5xx"}} {errors}\n'
        f'docstore_api_requests_total{{route="/health",method="GET",kind="health",status_class="2xx"}} 1000\n'
        f'docstore_provider_calls_total{{provider="storage",operation="read",outcome="error"}} {provider_errors}\n'
        f'docstore_build_info{{service="api",release="abc123"}} 1\n'
    )


def agent_metrics(failed: int) -> dict:
    return promtext.parse(f'docstore_agent_runs_terminal_total{{outcome="failed",stop_reason="model_error"}} {failed}\n')


def probe(at, api_up=True, agent_up=True, api=None, agent=None):
    return Probe(at, api_up, agent_up, api if api is not None else api_metrics(0, 0), agent if agent is not None else agent_metrics(0))


def test_unavailable_fires_after_three_failed_checks_and_clears_on_one_success():
    evaluator = Evaluator([RULES["api_unavailable"]])
    probes = [probe(0, api_up=False, api={}), probe(30, api_up=False, api={})]
    assert evaluator.step(probes) == []

    probes.append(probe(60, api_up=False, api={}))
    assert [(r.name, s) for r, s in evaluator.step(probes)] == [("api_unavailable", "firing")]
    probes.append(probe(90, api_up=False, api={}))
    assert evaluator.step(probes) == []  # no repeat while still firing

    probes.append(probe(120))
    assert [(r.name, s) for r, s in evaluator.step(probes)] == [("api_unavailable", "resolved")]


def test_error_rate_needs_a_minimum_sample_and_ignores_health_checks():
    rule = RULES["api_errors_high"]
    # 2 of 10 failed: 20 %, but only 10 requests: not judged.
    assert rule.check([probe(0, api=api_metrics(0, 0)), probe(60, api=api_metrics(10, 2))]) is False
    # 3 of 40 failed: 7.5 % over the minimum: fires. The 1000 health checks do not dilute it.
    assert rule.check([probe(0, api=api_metrics(0, 0)), probe(60, api=api_metrics(40, 3))]) is True
    # 1 of 40: 2.5 %: fine.
    assert rule.check([probe(0, api=api_metrics(0, 0)), probe(60, api=api_metrics(40, 1))]) is False


def test_missing_metrics_never_clear_an_alert():
    evaluator = Evaluator([RULES["agent_failures"]])
    probes = [probe(0, agent=agent_metrics(0)), probe(60, agent=agent_metrics(3))]
    assert [s for _, s in evaluator.step(probes)] == ["firing"]

    unreadable = [Probe(90, True, True, None, None), Probe(120, True, True, None, None)]
    assert RULES["agent_failures"].check(unreadable) is None
    assert evaluator.step(unreadable) == []
    assert "agent_failures" in evaluator.firing


def test_counter_reset_after_a_restart_is_not_a_negative_rate():
    rule = RULES["agent_failures"]
    assert rule.check([probe(0, agent=agent_metrics(10)), probe(60, agent=agent_metrics(1))]) is False


def test_provider_failures_and_old_readings_outside_the_window():
    rule = RULES["provider_failures"]
    assert rule.check([probe(0, api=api_metrics(0, 0, provider_errors=0)),
                       probe(60, api=api_metrics(0, 0, provider_errors=5))]) is True
    # Five errors that happened more than five minutes ago are outside the window.
    assert rule.check([probe(0, api=api_metrics(0, 0, provider_errors=0)),
                       probe(100, api=api_metrics(0, 0, provider_errors=5)),
                       probe(300, api=api_metrics(0, 0, provider_errors=5)),
                       probe(500, api=api_metrics(0, 0, provider_errors=5))]) is False
    # One reading is not a window: no verdict either way.
    assert rule.check([probe(500, api=api_metrics(0, 0, provider_errors=5))]) is None


def test_telemetry_missing_only_when_the_service_is_up():
    rule = RULES["telemetry_missing"]
    up_without_metrics = [Probe(t, True, True, None, agent_metrics(0)) for t in (0, 30, 60)]
    down = [Probe(t, False, True, None, agent_metrics(0)) for t in (0, 30, 60)]
    assert rule.check(up_without_metrics) is True
    assert rule.check(down) is False


def test_the_message_names_owner_release_and_first_step(monkeypatch):
    monkeypatch.setenv("ALERT_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T000/B000/SECRET")
    rule = RULES["api_unavailable"]

    text = alerts.message(rule, "firing", "abc123", "2026-11-30T15:00:00+00:00")

    assert "api_unavailable" in text and "abc123" in text and rule.owner in text
    assert "runbooks/observability.md" in text
    assert "SECRET" not in text
    assert "cleared" in alerts.message(rule, "resolved", "abc123", "t")


def test_release_comes_from_build_info():
    assert alerts.release_of(probe(0, api=api_metrics(1, 0))) == "abc123"
    assert alerts.release_of(Probe(0, False, False, None, None)) == "unknown"
