"""Outage windows from a stream of availability samples (Phase 3, docs/HW3-M2-RECOVERY.md).

A sample is (time in seconds, ok). A prober asks the same thing every `interval` seconds; an outage is a run of
failed samples. The true start of an outage lies between the last good sample and the first failed one, and its
true end between the last failed and the next good one, so each outage is reported two ways:

  observed      first failed sample to last failed sample (a lower bound; zero for a single failed sample)
  upper_bound   last good sample before it to first good sample after it (cannot be exceeded)

Pure functions, no I/O, so the arithmetic can be tested.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Outage:
    first_failure: float
    last_failure: float
    last_good_before: float | None
    first_good_after: float | None
    failed_samples: int

    @property
    def observed(self) -> float:
        return round(self.last_failure - self.first_failure, 2)

    @property
    def upper_bound(self) -> float | None:
        if self.last_good_before is None or self.first_good_after is None:
            return None
        return round(self.first_good_after - self.last_good_before, 2)


def outages(samples: list[tuple[float, bool]]) -> list[Outage]:
    """Every run of failed samples, in time order. Samples must be sorted by time."""
    found: list[Outage] = []
    last_good: float | None = None
    start: float | None = None
    previous_bad = 0.0
    count = 0
    for when, ok in samples:
        if ok:
            if start is not None:
                found.append(Outage(start, previous_bad, last_good, when, count))
                start, count = None, 0
            last_good = when
        else:
            if start is None:
                start = when
            previous_bad = when
            count += 1
    if start is not None:
        found.append(Outage(start, previous_bad, last_good, None, count))
    return found


def summarize(samples: list[tuple[float, bool]], window: tuple[float, float] | None = None) -> dict:
    """Counts and outages inside an optional (from, to) window."""
    if window is not None:
        samples = [s for s in samples if window[0] <= s[0] <= window[1]]
    runs = outages(samples)
    return {
        "samples": len(samples),
        "failed": sum(1 for _, ok in samples if not ok),
        "outages": [{"observed_s": o.observed, "upper_bound_s": o.upper_bound, "failed_samples": o.failed_samples,
                     "first_failure": o.first_failure} for o in runs],
        "longest_observed_s": max((o.observed for o in runs), default=0.0),
        "longest_upper_bound_s": max((o.upper_bound for o in runs if o.upper_bound is not None), default=0.0),
    }


def parse(lines: list[str]) -> list[tuple[float, bool]]:
    """Probe file lines: '<epoch seconds> <http status or 0 for no answer> <elapsed ms>'."""
    parsed = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 2:
            parsed.append((float(fields[0]), fields[1] == "200"))
    return sorted(parsed)


VM_COLUMNS = ("api_live", "api_ready", "agent_live", "agent_ready")


def parse_vm(lines: list[str], column: str) -> list[tuple[float, bool]]:
    """VM prober lines: '<epoch> <api health> <api ready> <agent health> <agent ready>' (000 or 0: no answer)."""
    index = VM_COLUMNS.index(column) + 1
    parsed = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 5:
            parsed.append((float(fields[0]), fields[index] == "200"))
    return sorted(parsed)
