"""The arithmetic behind the capacity report (scripts/capacity), on a few synthetic sampler lines."""

import importlib.util
import sys
from pathlib import Path

CAPACITY = Path(__file__).parent.parent / "scripts" / "capacity"
sys.path.insert(0, str(CAPACITY))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, CAPACITY / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


summarize = load("summarize")
analyze = load("analyze")

MIB = 1048576


def host(t: float, avail_kb: int, swap_kb: int, user: int, sys_: int, idle: int, steal: int) -> str:
    # host <t> <MemAvailable kB> <swap used kB> <MemTotal kB> <load1> <user> <sys> <idle> <iowait> <steal> <rx> <tx> 0 0
    return f"host {t} {avail_kb} {swap_kb} 974968 1.00 {user} {sys_} {idle} 0 {steal} {int(t) * 1000} 0 0 0"


def ctr(t: float, anon_mib: int, current_mib: int, swap_mib: int, cpu_usec: int) -> str:
    # ctr <t> <name> <current> <anon> <swap> <cpu usec> <pids> <oom kills> <limit>
    return (f"ctr {t} document-storage-api {current_mib * MIB} {anon_mib * MIB} {swap_mib * MIB} "
            f"{cpu_usec} 6 0 {512 * MIB}")


def write(tmp_path: Path, lines: list[str]) -> str:
    path = tmp_path / "samples.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_cpu_shares_are_deltas_over_the_window_and_steal_is_its_own_share(tmp_path: Path):
    path = write(tmp_path, [
        host(100, 600_000, 100_000, 0, 0, 0, 0),
        host(110, 500_000, 300_000, 10, 10, 40, 40),   # in 100 ticks: 10% user, 10% sys, 40% idle, 40% stolen
        host(120, 550_000, 200_000, 20, 20, 80, 80),
    ])
    result = summarize.summarise(summarize.load(path), 100, 120)

    assert result["cpu_user_pct"] == 10.0 and result["cpu_sys_pct"] == 10.0
    assert result["cpu_steal_pct"] == 40.0 and result["cpu_busy_pct"] == 20.0
    assert result["mem_available_mib_min"] == round(500_000 / 1024, 1)
    assert result["swap_used_mib_max"] == round(300_000 / 1024, 1)


def test_container_cores_come_from_cpu_time_over_wall_time(tmp_path: Path):
    path = write(tmp_path, [host(100, 1, 0, 0, 0, 0, 0), ctr(100, 50, 60, 5, 0), ctr(110, 60, 70, 9, 5_000_000)])
    api = summarize.summarise(summarize.load(path), 100, 110)["containers"]["api"]

    assert api["cpu_cores_mean"] == 0.5          # 5 CPU-seconds in 10 s
    assert api["anon_mib_max"] == 60 and api["swap_mib_max"] == 9
    assert api["footprint_mib_max"] == 79        # resident plus swapped
    assert api["limit_mib"] == 512


def test_a_window_ends_at_the_first_end_mark_after_its_start(tmp_path: Path):
    marks = tmp_path / "marks.txt"
    marks.write_text("90 ng-start\n95 other-end\n100 ng-start\n80 ng-end\n130 ng-end\n140 ng-end\n", encoding="utf-8")

    assert analyze.windows(marks) == {"ng": (100.0, 130.0)}


def test_upload_amplification_is_the_peak_rise_over_the_level_before(tmp_path: Path):
    rows = [(t, 0.0, 40.0 * MIB, 0.0, 0.0, 6.0, 0.0, 512.0 * MIB) for t in (70, 80, 90)]
    rows += [(105, 0.0, 130.0 * MIB, 0.0, 0.0, 6.0, 0.0, 512.0 * MIB)]
    result = analyze.upload_memory(rows, {"up-150": (100.0, 112.0)})["up-150"]

    assert result["rise_mib"] == 90.0 and result["amplification_x"] == 0.6
    assert result["peak_pct_of_limit_anon"] == round(100 * 130 / 512, 1)
