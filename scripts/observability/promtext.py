"""
    Read the Prometheus text that /metrics serves, and answer simple questions
    about it: totals, differences between two readings, and percentiles from
    a histogram's buckets.
"""

import math
import re
from collections.abc import Callable

Sample = tuple[str, frozenset[tuple[str, str]]]
_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(.*)\})?\s+(\S+)$')
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse(text: str) -> dict[Sample, float]:
    samples: dict[Sample, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = _LINE.match(line.strip())
        if not match:
            continue
        name, _, labels, value = match.groups()
        pairs = frozenset(_LABEL.findall(labels or ""))
        try:
            samples[(name, pairs)] = float(value.replace("+Inf", "inf"))
        except ValueError:
            continue
    return samples


Filter = Callable[[dict[str, str]], bool]
Samples = dict[Sample, float]


def where(**wanted: str) -> Filter:
    """A filter matching samples whose labels have all these values."""
    def check(labels: dict[str, str]) -> bool:
        return all(labels.get(name) == value for name, value in wanted.items())
    return check


def total(samples: dict[Sample, float], name: str, where: Filter | None = None) -> float:
    return sum(v for (n, labels), v in samples.items()
               if n == name and (where is None or where(dict(labels))))


def delta(before: dict[Sample, float], after: dict[Sample, float]) -> dict[Sample, float]:
    """after - before for counters. A value that went down means a restart: count from 0."""
    out = {}
    for key, value in after.items():
        old = before.get(key, 0.0)
        out[key] = value - old if value >= old else value
    return out


def quantile(samples: dict[Sample, float], name: str, q: float, where: Filter | None = None) -> float | None:
    """
        Estimate a percentile from histogram buckets, interpolating inside the
        bucket like Prometheus does. None when there are no observations.
        Accurate only to the bucket width (see LATENCY_BUCKETS).
    """
    buckets: dict[float, float] = {}
    for (n, labels), value in samples.items():
        if n != f"{name}_bucket":
            continue
        label_map = dict(labels)
        le = float(label_map.pop("le").replace("+Inf", "inf"))
        if where is not None and not where(label_map):
            continue
        buckets[le] = buckets.get(le, 0.0) + value
    if not buckets:
        return None
    bounds = sorted(buckets)
    count = buckets[bounds[-1]]
    if count <= 0:
        return None
    rank = q * count
    previous_bound, previous_count = 0.0, 0.0
    for bound in bounds:
        if buckets[bound] >= rank:
            if math.isinf(bound):
                return previous_bound  # above the largest bucket: report its edge
            in_bucket = buckets[bound] - previous_count
            if in_bucket <= 0:
                return bound
            return previous_bound + (bound - previous_bound) * (rank - previous_count) / in_bucket
        previous_bound, previous_count = bound, buckets[bound]
    return previous_bound


def label_values(samples: dict[Sample, float], name: str, label: str) -> list[str]:
    return sorted({dict(labels).get(label, "") for (n, labels) in samples if n == name})
