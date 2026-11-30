"""The in-process metrics and the parser the scripts use to read them back."""

import pytest

from app.observability.metrics import MAX_SERIES, Registry
from scripts.observability import promtext


def test_counter_gauge_and_histogram_render_and_parse_back():
    registry = Registry()
    requests = registry.counter("t_requests_total", "Requests", ["route", "status_class"])
    active = registry.gauge("t_active", "Active", ["service"])
    duration = registry.histogram("t_duration_seconds", "Duration", ["route"], buckets=(0.1, 1.0))

    requests.inc(route="/v1/workflows/{workflow_id}", status_class="2xx")
    requests.inc(2, route="/v1/workflows/{workflow_id}", status_class="2xx")
    active.set(3, service="agent")
    duration.observe(0.05, route="/x")
    duration.observe(0.5, route="/x")
    duration.observe(5, route="/x")

    samples = promtext.parse(registry.render())

    assert promtext.total(samples, "t_requests_total") == 3
    assert promtext.total(samples, "t_active") == 3
    assert promtext.total(samples, "t_duration_seconds_count") == 3
    assert samples[("t_duration_seconds_bucket", frozenset({("route", "/x"), ("le", "0.1")}))] == 1
    assert samples[("t_duration_seconds_bucket", frozenset({("route", "/x"), ("le", "1")}))] == 2
    assert samples[("t_duration_seconds_bucket", frozenset({("route", "/x"), ("le", "+Inf")}))] == 3
    assert "# TYPE t_duration_seconds histogram" in registry.render()


def test_labels_must_match_the_declared_names():
    counter = Registry().counter("t_total", "x", ["outcome"])

    with pytest.raises(ValueError):
        counter.inc(outcome="ok", run_id="run_123")
    with pytest.raises(ValueError):
        counter.inc()


@pytest.mark.parametrize("value", [
    "/projects/ATLAS/notes/secret.md?token=abc",
    "Bearer sk-live-123 456",
    "line\nbreak",
    "x" * 200,
])
def test_a_label_value_that_is_not_plain_becomes_other(value):
    counter = Registry().counter("t_total", "x", ["route"])
    counter.inc(route=value)

    assert value not in counter.render()[0]
    assert counter.value(route="other") == 1


def test_the_number_of_series_is_capped():
    counter = Registry().counter("t_total", "x", ["route"])
    for i in range(MAX_SERIES + 50):
        counter.inc(route=f"r{i}")

    assert len(counter.values) == MAX_SERIES + 1  # the rest are counted under "other"
    assert counter.value(route="other") == 50


def test_a_counter_cannot_go_down_and_a_name_cannot_change_shape():
    registry = Registry()
    counter = registry.counter("t_total", "x", ["a"])
    with pytest.raises(ValueError):
        counter.inc(-1, a="x")
    assert registry.counter("t_total", "x", ["a"]) is counter
    with pytest.raises(ValueError):
        registry.gauge("t_total", "x", ["a"])


def test_percentiles_come_from_the_buckets():
    registry = Registry()
    duration = registry.histogram("t_seconds", "x", buckets=(0.1, 0.2, 0.5, 1.0))
    for _ in range(90):
        duration.observe(0.05)
    for _ in range(10):
        duration.observe(0.4)
    samples = promtext.parse(registry.render())

    assert promtext.quantile(samples, "t_seconds", 0.5) <= 0.1
    assert 0.2 < promtext.quantile(samples, "t_seconds", 0.95) <= 0.5
    assert promtext.quantile(promtext.parse(""), "t_seconds", 0.95) is None


def test_delta_treats_a_drop_as_a_restart():
    before = promtext.parse("a_total 10\nb_total 5\n")
    after = promtext.parse("a_total 15\nb_total 2\n")

    window = promtext.delta(before, after)

    assert promtext.total(window, "a_total") == 5
    assert promtext.total(window, "b_total") == 2


def test_large_values_keep_their_precision():
    registry = Registry()
    started = registry.gauge("t_start_time_seconds", "x")
    started.set(1796073615.25)

    assert promtext.total(promtext.parse(registry.render()), "t_start_time_seconds") == 1796073615.25
