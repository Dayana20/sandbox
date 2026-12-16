"""
    In-process metrics in the Prometheus text format, with no extra dependency.

    Each process (the API, the agent) keeps its own counters in memory and
    serves them on its /metrics route. They reset when the process restarts;
    a reader computes rates from two readings and treats a drop as a restart.

    Labels must come from a small fixed set of values (a route template, an
    outcome, a provider name). Never a request id, run id, user id, file path,
    URL or error message. As a guard, a metric keeps at most MAX_SERIES label
    combinations; anything beyond that is counted under "other".
"""

import math
import re
import threading
from collections.abc import Iterable, Sequence

MAX_SERIES = 200
_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
# A label value is short and plain: letters, digits and a few separators.
_VALUE = re.compile(r"^[A-Za-z0-9_.:/{}\-]{1,80}$")

# Seconds. Fast reads are milliseconds; an agent run can take most of a minute.
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)


def _clean(value: object) -> str:
    text = str(value)
    return text if _VALUE.fullmatch(text) else "other"


class _Metric:
    kind = ""

    def __init__(self, name: str, help_text: str, labels: Sequence[str] = ()):
        if not _NAME.fullmatch(name):
            raise ValueError(f"bad metric name {name!r}")
        self.name = name
        self.help = help_text
        self.label_names = tuple(labels)
        self._lock = threading.Lock()

    def _key(self, labels: dict[str, object], existing: Iterable[tuple[str, ...]]) -> tuple[str, ...]:
        if set(labels) != set(self.label_names):
            raise ValueError(f"{self.name} takes labels {self.label_names}, got {tuple(labels)}")
        key = tuple(_clean(labels[n]) for n in self.label_names)
        existing = list(existing)
        if key not in existing and len(existing) >= MAX_SERIES:
            key = tuple("other" for _ in self.label_names)
        return key

    def _labels(self, key: tuple[str, ...], extra: dict[str, str] | None = None) -> str:
        pairs = list(zip(self.label_names, key)) + list((extra or {}).items())
        if not pairs:
            return ""
        return "{" + ",".join(f'{n}="{v}"' for n, v in pairs) + "}"

    def render(self) -> list[str]:
        raise NotImplementedError


class Counter(_Metric):
    kind = "counter"

    def __init__(self, name: str, help_text: str, labels: Sequence[str] = ()):
        super().__init__(name, help_text, labels)
        self.values: dict[tuple[str, ...], float] = {}

    def inc(self, amount: float = 1.0, **labels: object) -> None:
        if amount < 0:
            raise ValueError("a counter only goes up")
        with self._lock:
            key = self._key(labels, self.values)
            self.values[key] = self.values.get(key, 0.0) + amount

    def value(self, **labels: object) -> float:
        with self._lock:
            return self.values.get(tuple(_clean(labels[n]) for n in self.label_names), 0.0)

    def render(self) -> list[str]:
        with self._lock:
            return [f"{self.name}{self._labels(k)} {_num(v)}" for k, v in sorted(self.values.items())]


class Gauge(_Metric):
    kind = "gauge"

    def __init__(self, name: str, help_text: str, labels: Sequence[str] = ()):
        super().__init__(name, help_text, labels)
        self.values: dict[tuple[str, ...], float] = {}

    def set(self, value: float, **labels: object) -> None:
        with self._lock:
            self.values[self._key(labels, self.values)] = float(value)

    def add(self, amount: float, **labels: object) -> None:
        with self._lock:
            key = self._key(labels, self.values)
            self.values[key] = self.values.get(key, 0.0) + amount

    def value(self, **labels: object) -> float:
        with self._lock:
            return self.values.get(tuple(_clean(labels[n]) for n in self.label_names), 0.0)

    def render(self) -> list[str]:
        with self._lock:
            return [f"{self.name}{self._labels(k)} {_num(v)}" for k, v in sorted(self.values.items())]


class Histogram(_Metric):
    kind = "histogram"

    def __init__(self, name: str, help_text: str, labels: Sequence[str] = (),
                 buckets: Sequence[float] = LATENCY_BUCKETS):
        super().__init__(name, help_text, labels)
        self.buckets = tuple(sorted(buckets))
        # key -> (count per bucket, sum, count)
        self.values: dict[tuple[str, ...], tuple[list[int], float, int]] = {}

    def observe(self, value: float, **labels: object) -> None:
        with self._lock:
            key = self._key(labels, self.values)
            counts, total, n = self.values.get(key, ([0] * len(self.buckets), 0.0, 0))
            for i, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[i] += 1
            self.values[key] = (counts, total + value, n + 1)

    def count(self, **labels: object) -> int:
        with self._lock:
            entry = self.values.get(tuple(_clean(labels[n]) for n in self.label_names))
            return entry[2] if entry else 0

    def render(self) -> list[str]:
        lines = []
        with self._lock:
            for key, (counts, total, n) in sorted(self.values.items()):
                for bound, c in zip(self.buckets, counts):
                    lines.append(f"{self.name}_bucket{self._labels(key, {'le': _num(bound)})} {c}")
                lines.append(f"{self.name}_bucket{self._labels(key, {'le': '+Inf'})} {n}")
                lines.append(f"{self.name}_sum{self._labels(key)} {_num(total)}")
                lines.append(f"{self.name}_count{self._labels(key)} {n}")
        return lines


def _num(value: float) -> str:
    if math.isinf(value):
        return "+Inf"
    # Full precision: a Unix timestamp rounded to 6 digits is off by hours.
    return str(int(value)) if float(value).is_integer() else repr(float(value))


class Registry:
    def __init__(self) -> None:
        self.metrics: dict[str, _Metric] = {}
        self._lock = threading.Lock()

    def _add(self, metric: _Metric) -> _Metric:
        with self._lock:
            existing = self.metrics.get(metric.name)
            if existing is not None:
                if type(existing) is not type(metric) or existing.label_names != metric.label_names:
                    raise ValueError(f"{metric.name} is already registered differently")
                return existing
            self.metrics[metric.name] = metric
            return metric

    def counter(self, name: str, help_text: str, labels: Sequence[str] = ()) -> Counter:
        metric = self._add(Counter(name, help_text, labels))
        assert isinstance(metric, Counter)
        return metric

    def gauge(self, name: str, help_text: str, labels: Sequence[str] = ()) -> Gauge:
        metric = self._add(Gauge(name, help_text, labels))
        assert isinstance(metric, Gauge)
        return metric

    def histogram(self, name: str, help_text: str, labels: Sequence[str] = (),
                  buckets: Sequence[float] = LATENCY_BUCKETS) -> Histogram:
        metric = self._add(Histogram(name, help_text, labels, buckets))
        assert isinstance(metric, Histogram)
        return metric

    def render(self) -> str:
        lines: list[str] = []
        for metric in sorted(self.metrics.values(), key=lambda m: m.name):
            lines.append(f"# HELP {metric.name} {metric.help}")
            lines.append(f"# TYPE {metric.name} {metric.kind}")
            lines.extend(metric.render())
        return "\n".join(lines) + "\n"


CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
