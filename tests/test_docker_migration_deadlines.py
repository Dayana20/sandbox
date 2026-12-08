"""The migration's time limits: real wall-clock deadlines, bounded Docker commands, and a rollback that is never blocked.

The scripts run for real, with stand-ins for `docker`, `sudo`, `ss` and `curl` that can hang, answer slowly or fail. Each test
has a short budget (seconds, not minutes) and asserts BOTH the exit status and how long the script actually took, because the
defect these guard against (a wait that counted tries instead of seconds, and a Docker command with no timeout) looks fine
until a command hangs.

POSIX only: the scripts need bash, `timeout` and /proc/uptime.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
DOCS = SCRIPTS.parent / "docs"
CHECK = SCRIPTS / "docker_store_check.sh"
CLOCK = SCRIPTS / "docker_migration_clock.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None or shutil.which("timeout") is None or not Path("/proc/uptime").exists(),
    reason="runs the scripts with POSIX stand-ins",
)


def shim(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


@pytest.fixture
def host(tmp_path: Path) -> dict[str, str]:
    """Stand-ins controlled by environment variables. Every docker call is appended to $FAKE_CALLS.

    FAKE_HANG=<seconds> makes docker sleep that long first (a hung daemon). FAKE_CURL_DELAY=<seconds> is a slow answer: like the
    real curl it gives up after `-m N` seconds with exit 28.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim(bin_dir, "sudo", 'exec "$@"\n')
    shim(bin_dir, "docker", 'echo "$*" >> "$FAKE_CALLS"\n[ -z "$FAKE_HANG" ] || sleep "$FAKE_HANG"\n'
         '[ "$FAKE_DOCKER" = down ] && exit 1\ncase "$1" in\n  info) exit 0 ;;\n'
         '  ps) case "$2" in -aq) printf "%s" "$FAKE_ALL" ;; *) printf "%s" "$FAKE_RUNNING" ;; esac ;;\nesac\n')
    shim(bin_dir, "ss", 'printf "%s" "$FAKE_LISTEN"\n')
    shim(bin_dir, "curl", 'max=0\nwhile [ $# -gt 0 ]; do [ "$1" = -m ] && max=$2; shift; done\n'
         'if [ -n "$FAKE_CURL_DELAY" ]; then\n  if [ "$FAKE_CURL_DELAY" -gt "$max" ] && [ "$max" -gt 0 ]; then sleep "$max"; exit 28; fi\n  sleep "$FAKE_CURL_DELAY"\nfi\n'
         '[ "$FAKE_HEALTH" = down ] && exit 7\nprintf \'{"status":"ok"}\'\n')
    calls = tmp_path / "docker-calls"
    calls.write_text("")
    (tmp_path / "boot_id").write_text("boot-A\n")                       # the test's own boot ID, so a test can "reboot"
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "CLOCK_DIR": str(tmp_path / "clock"),
            "BOOT_ID_FILE": str(tmp_path / "boot_id"),
            "FAKE_CALLS": str(calls), "FAKE_HANG": "", "FAKE_DOCKER": "up", "FAKE_RUNNING": "", "FAKE_ALL": "",
            "FAKE_LISTEN": "", "FAKE_HEALTH": "up", "FAKE_CURL_DELAY": ""}


def run(script: Path, env: dict[str, str], *args: str, **changes: str) -> tuple[subprocess.CompletedProcess[str], float]:
    began = time.monotonic()
    done = subprocess.run(["bash", str(script), *args], env={**env, **changes}, capture_output=True, text=True, timeout=120, check=False)
    return done, time.monotonic() - began


def calls(env: dict[str, str]) -> list[str]:
    return [line for line in Path(env["FAKE_CALLS"]).read_text().splitlines() if line]


def clock_log(env: dict[str, str], name: str) -> str:
    path = Path(env["CLOCK_DIR"]) / f"{name}.log"
    return path.read_text() if path.exists() else ""


# --- the clock ------------------------------------------------------------------------------------------------------------


def test_a_clock_counts_down_in_real_seconds_and_cannot_be_restarted_by_accident(host):
    assert run(CLOCK, host, "start", "forward")[0].returncode == 0
    first = int(run(CLOCK, host, "left", "forward")[0].stdout)
    time.sleep(2.1)
    second = int(run(CLOCK, host, "left", "forward")[0].stdout)

    assert 880 <= first <= 900 and 1 <= first - second <= 4                      # seconds, not tries
    refused = run(CLOCK, host, "start", "forward")[0]                           # would extend the deadline
    assert refused.returncode == 1 and "already exists" in refused.stderr
    assert run(CLOCK, host, "reset", "forward")[0].returncode == 0 and run(CLOCK, host, "start", "forward", "30")[0].returncode == 0


def test_the_budgets_are_15_minutes_forward_and_25_minutes_for_the_rollback(host):
    assert "CLOCK  forward started: 900s" in run(CLOCK, host, "start", "forward")[0].stdout
    assert "CLOCK  rollback started: 1500s" in run(CLOCK, host, "start", "rollback")[0].stdout


def test_a_spent_forward_deadline_starts_nothing_and_fails(host, tmp_path):
    marker = tmp_path / "started"
    run(CLOCK, host, "start", "forward", "0")
    done, took = run(CLOCK, host, "run", "forward", "load", "60", "touch", str(marker))

    assert done.returncode == 1 and not marker.exists() and took < 5
    assert "was not started" in done.stderr and "REFUSED load" in clock_log(host, "forward")
    assert run(CLOCK, host, "left", "forward")[0].returncode == 1
    assert run(CLOCK, host, "stage", "forward", "verify")[0].returncode == 1


def test_no_forward_clock_means_no_forward_step(host, tmp_path):
    marker = tmp_path / "started"
    done, _ = run(CLOCK, host, "run", "forward", "stop", "60", "touch", str(marker))

    assert done.returncode == 1 and not marker.exists() and "no forward clock" in done.stderr


def test_a_command_that_hangs_is_killed_at_its_limit_and_fails(host):
    run(CLOCK, host, "start", "forward")
    done, took = run(CLOCK, host, "run", "forward", "load", "2", "sleep", "60")

    assert done.returncode == 1 and 2 <= took < 12
    assert "timed out after 2s" in done.stderr and "TIMEOUT load after 2s" in clock_log(host, "forward")


def test_a_command_is_held_to_the_time_left_on_the_forward_clock_not_just_its_own_limit(host):
    run(CLOCK, host, "start", "forward", "3")
    done, took = run(CLOCK, host, "run", "forward", "load", "600", "sleep", "60")    # its own limit alone would allow 10 minutes

    assert done.returncode == 1 and took < 14
    assert "forward deadline" in done.stderr


def test_a_command_that_fails_fails_the_stage_with_its_own_status_and_one_that_succeeds_records_its_time(host):
    run(CLOCK, host, "start", "forward")
    assert run(CLOCK, host, "run", "forward", "bad", "10", "sh", "-c", "exit 7")[0].returncode == 7
    ok, _ = run(CLOCK, host, "run", "forward", "good", "10", "sh", "-c", "sleep 1")

    assert ok.returncode == 0 and re.search(r"STAGE  good  ok  took=[12]s  elapsed=\d+s  remaining=\d+s", ok.stdout)
    log = clock_log(host, "forward")
    assert "RUN bad rc=7" in log and re.search(r"RUN good rc=0 took=[12]s elapsed=\d+s remaining=\d+s", log)


def test_stages_record_the_elapsed_time(host):
    run(CLOCK, host, "start", "forward")
    time.sleep(1.1)
    done = run(CLOCK, host, "stage", "forward", "image-loaded")[0]

    assert done.returncode == 0 and re.search(r"STAGE  image-loaded  elapsed=[12]s  remaining=89\ds", done.stdout)
    assert "STAGE image-loaded elapsed=" in clock_log(host, "forward")


def test_a_spent_forward_clock_does_not_touch_the_rollback_which_has_its_own(host):
    run(CLOCK, host, "start", "forward", "0")
    assert run(CLOCK, host, "left", "forward")[0].returncode == 1
    run(CLOCK, host, "start", "rollback")

    ok, _ = run(CLOCK, host, "run", "rollback", "stop", "10", "true")
    assert ok.returncode == 0 and "elapsed=" in ok.stdout
    assert int(run(CLOCK, host, "left", "rollback")[0].stdout) > 1400


def test_a_rollback_that_was_never_started_starts_itself_rather_than_refusing(host):
    done, _ = run(CLOCK, host, "run", "rollback", "stop", "10", "true")

    assert done.returncode == 0 and "starting it now" in done.stderr and (Path(host["CLOCK_DIR"]) / "rollback.clock").exists()


def test_a_rollback_past_its_budget_still_runs_each_step_under_that_steps_own_limit(host):
    run(CLOCK, host, "start", "rollback", "0")
    ok, _ = run(CLOCK, host, "run", "rollback", "start-original", "10", "true")
    hung, took = run(CLOCK, host, "run", "rollback", "start-original", "2", "sleep", "60")
    staged = run(CLOCK, host, "stage", "rollback", "after")[0]

    assert ok.returncode == 0 and "OVER BUDGET" in ok.stderr
    assert hung.returncode == 1 and took < 12                    # still individually bounded
    assert staged.returncode == 0 and "OVER BUDGET" in staged.stderr


# The wait loops count whole seconds of host uptime (documented), so a wait of N seconds measures N-1 to N: lower bounds below allow that.


def uptime() -> int:
    return int(Path("/proc/uptime").read_text().split()[0].split(".")[0])


def test_a_reboot_voids_the_clock_forward_refuses_and_the_rollback_is_unaffected(host):
    clock_dir = Path(host["CLOCK_DIR"])
    clock_dir.mkdir()
    for name in ("forward", "rollback"):
        (clock_dir / f"{name}.clock").write_text(f"{uptime() + 100000} 900\n")        # started "in the future": uptime restarted

    forward = run(CLOCK, host, "left", "forward")[0]
    rollback = run(CLOCK, host, "left", "rollback")[0]
    assert forward.returncode == 1 and "rebooted" in forward.stderr
    assert rollback.returncode == 0 and int(rollback.stdout) > 1000


def test_a_clock_name_and_a_budget_are_validated(host):
    assert run(CLOCK, host, "start", "sideways")[0].returncode == 2
    assert run(CLOCK, host, "start", "forward", "soon")[0].returncode == 2
    assert run(CLOCK, host, "run", "forward", "x", "ten", "true")[0].returncode == 2


# --- the check script: Docker cannot hang it, and the waits are on the wall clock ----------------------------------


def test_a_docker_command_that_hangs_fails_the_guard_after_its_timeout(host):
    done, took = run(CHECK, host, "guard", "running", FAKE_HANG="60", DOCKER_TIMEOUT="2")

    assert done.returncode == 1 and took < 12
    assert "cannot be evaluated" in done.stdout                    # a guard that cannot look is a failed guard, never a pass


@pytest.mark.parametrize("mode", ["inventory", "verify"])
def test_the_other_modes_cannot_hang_either(host, mode, tmp_path):
    args = ["inventory"] if mode == "inventory" else ["verify", str(tmp_path / "no-record.json"), "sha256:x"]
    done, took = run(CHECK, host, *args, FAKE_HANG="60", DOCKER_TIMEOUT="1")

    assert took < 40                                               # a dozen Docker calls at 1 s each, never 60 s each
    assert "did not answer within 1s" in done.stderr
    if mode == "verify":
        assert done.returncode == 1 and "CHECKS FAILED" in done.stdout


def test_wait_docker_ends_on_the_wall_clock_even_when_every_try_hangs(host):
    # The defect: `for _ in $(seq 1 120)` counted tries, and one `docker info` that hung stalled the loop for ever.
    done, took = run(CHECK, host, "wait-docker", "3", FAKE_HANG="60", DOCKER_TIMEOUT="2")

    assert done.returncode == 1 and 2 <= took < 12
    assert "within 3s (wall clock)" in done.stderr


def test_wait_docker_ends_on_the_wall_clock_when_every_try_fails_at_once(host):
    done, took = run(CHECK, host, "wait-docker", "3", FAKE_DOCKER="down")

    assert done.returncode == 1 and 2 <= took < 8                 # three seconds, not three tries of a loop that costs more


def test_wait_health_ends_on_the_wall_clock_when_the_answers_are_slow(host):
    # Each try used to cost up to 4 s (curl -m 3 plus sleep 1) against a count of `secs` tries: 300 tries could take 20 minutes.
    done, took = run(CHECK, host, "wait-health", "5", FAKE_CURL_DELAY="30")

    assert done.returncode == 1 and 4 <= took < 10
    assert "within 5s (wall clock)" in done.stderr


def test_wait_health_succeeds_when_a_slow_answer_finally_comes_in_time(host):
    done, _ = run(CHECK, host, "wait-health", "10", FAKE_CURL_DELAY="1")

    assert done.returncode == 0 and "PASS  health ok" in done.stdout


# --- the check script under a deadline clock ---------------------------------------------------------------------------


def test_with_a_spent_forward_deadline_every_guard_and_wait_fails_at_once_and_runs_nothing(host):
    run(CLOCK, host, "start", "forward", "0")
    forward = {"DEADLINE_CLOCK": "forward"}

    for args in (("guard", "running"), ("guard", "none"), ("wait-docker", "120"), ("wait-health", "300")):
        done, took = run(CHECK, host, *args, **forward)
        assert done.returncode == 1 and took < 5, args
    verify, _ = run(CHECK, host, "verify", "/nonexistent", "sha256:x", **forward)
    assert verify.returncode == 1 and "CHECKS FAILED" in verify.stdout
    assert calls(host) == []                                       # Docker was never even asked


def test_a_wait_is_cut_to_the_time_left_on_the_forward_clock(host):
    run(CLOCK, host, "start", "forward", "3")
    done, took = run(CHECK, host, "wait-health", "300", FAKE_HEALTH="down", DEADLINE_CLOCK="forward")

    assert done.returncode == 1 and took < 10                      # 300 s asked for, 3 s left
    # Whole seconds of uptime: if a second ticks over between starting the clock and the check, 2 s are left.
    assert "within 3s" in done.stderr or "within 2s" in done.stderr


def test_without_a_forward_clock_a_forward_guard_fails_closed(host):
    done, _ = run(CHECK, host, "guard", "running", DEADLINE_CLOCK="forward")

    assert done.returncode == 1 and calls(host) == []


def test_the_rollbacks_guards_and_waits_still_work_when_the_forward_deadline_and_the_rollback_budget_are_spent(host):
    run(CLOCK, host, "start", "forward", "0")
    run(CLOCK, host, "start", "rollback", "0")
    rollback = {"DEADLINE_CLOCK": "rollback"}

    assert run(CHECK, host, "guard", "running", **rollback)[0].returncode == 0
    assert run(CHECK, host, "wait-docker", "5", **rollback)[0].returncode == 0
    assert run(CHECK, host, "wait-health", "5", **rollback)[0].returncode == 0
    assert run(CHECK, host, "guard", "running", DEADLINE_CLOCK="forward")[0].returncode == 1      # while forward stays refused


def test_a_chain_stops_at_a_spent_deadline_a_hung_docker_and_a_timed_out_step(host, tmp_path):
    marker = tmp_path / "must-not-exist"
    run(CLOCK, host, "start", "forward", "0")
    for first in (
        f"bash {CLOCK} run forward step 10 true",                       # spent deadline
        f"DEADLINE_CLOCK=forward bash {CHECK} guard none",              # spent deadline in a guard
        f"bash {CLOCK} run rollback hang 1 sleep 60",                   # a timeout (rollback clock: only the step's own limit)
    ):
        done = subprocess.run(["bash", "-c", f"{first} && touch {marker}"], env={**host, "FAKE_HANG": "60"}, capture_output=True, text=True, timeout=60, check=False)
        assert done.returncode != 0 and not marker.exists(), first


# --- the procedure's text uses all of this ----------------------------------------------------------------------------

PLAN = (DOCS / "HW3-M2-PRODUCTION-DOCKER-MIGRATION.md").read_text(encoding="utf-8")
CHECKLIST = (DOCS / "HW3-M2-DOCKER-MIGRATION-CHECKLIST.md").read_text(encoding="utf-8")


def code_blocks(text: str) -> str:
    return "\n".join(re.findall(r"```(?:sh|bash)?\n(.*?)```", text, flags=re.DOTALL))


def window_commands(text: str, start: str, end: str | None = None) -> list[str]:
    """The command segments of the code blocks between two markers, with quoted text, $(...) and comments removed."""
    first = text.rindex("```", 0, text.index(start))                 # begin at the fence that opens the block holding `start`
    section = text[first:(text.index(end) if end else len(text))]
    segments = []
    for line in code_blocks(section).replace("\\\n", " ").splitlines():
        line = re.sub(r"\s#.*$", "", line.strip())
        line = re.sub(r"\$\([^)]*\)", "X", re.sub(r"\"[^\"]*\"|'[^']*'", "X", line))
        segments += [s.strip() for s in re.split(r"&&|;|\|\||\|", line) if s.strip() and not s.strip().startswith("#")]
    return segments


TOUCHES_THE_HOST = re.compile(r"\bsudo\b|(?<![\w/~.$-])docker\b(?!-)|\bsystemctl\b|\bdockerd\b")
BOUNDED = ("$CLK run ", "$CLK start", "$CLK stage", "$CLK reset", "$CLK show", "$FW ", "$RB ", "sudo timeout ")

WINDOWS = {
    "forward": lambda: window_commands(PLAN, "$CLK start forward", "### 7.3 After the migration"),
    "rollback": lambda: window_commands(PLAN, "$CLK reset rollback; $CLK start rollback", "**Why two instances cannot run together.**"),
    "checklist rollback": lambda: window_commands(CHECKLIST, "$CLK reset rollback; $CLK start rollback", "### After the window"),
}


@pytest.mark.parametrize("name", sorted(WINDOWS))
def test_every_command_that_touches_docker_or_the_host_in_the_window_runs_bounded(name: str):
    segments = WINDOWS[name]()
    assert len(segments) > 8                                           # the walk found the procedure, not an empty slice
    unbounded = [s for s in segments if TOUCHES_THE_HOST.search(s) and not s.startswith(BOUNDED)]
    assert unbounded == []


def test_the_forward_and_the_rollback_each_run_on_their_own_clock_in_the_plan():
    assert 'FW="env DEADLINE_CLOCK=forward bash $HOME/docker-migration/docker_store_check.sh"' in PLAN
    assert 'RB="env DEADLINE_CLOCK=rollback bash $HOME/docker-migration/docker_store_check.sh"' in PLAN
    assert "$CLK start forward" in PLAN and "$CLK start rollback" in PLAN
    forward_section = PLAN[PLAN.index("### 7.2 During the window"):PLAN.index("### 7.3 After the migration")]
    rollback_section = PLAN[PLAN.index("## 8. Rollback"):PLAN.index("**Why two instances cannot run together.**")]
    # The rollback never reads the forward clock: it uses no forward command at all.
    assert "$RB" in rollback_section and "$FW" not in rollback_section and "run forward" not in rollback_section
    assert "run rollback" in rollback_section and "run forward" in forward_section and "run rollback" not in forward_section


def test_every_slow_step_is_a_bounded_run_on_a_clock():
    for label, limit in (("stop", 45), ("write-setting", 20), ("validate-setting", 30), ("restart-docker", 180), ("load", 600), ("recreate", 300)):
        assert f"run forward {label} {limit} " in PLAN, label
    for label, limit in (("stop", 45), ("restart-docker", 180), ("start-original", 60), ("recreate-original", 300)):
        assert f"run rollback {label} {limit} " in PLAN, label
    assert "$FW wait-docker 120" in PLAN and "$FW wait-health 300" in PLAN and "$RB wait-health 300" in PLAN


def test_the_documented_worst_cases_match_the_enforced_budgets():
    # forward 900 s; rollback main path 45+20+20+30+180+120+20+20+20+60+300 = 835 s; plus the fallback 20+300+300 = 1455 s <= 1500 s
    assert 45 + 20 + 20 + 30 + 180 + 120 + 20 + 20 + 20 + 60 + 300 == 835 and 835 + 20 + 300 + 300 == 1455 <= 1500
    assert 900 + 1455 == 2355 and 2355 / 60 < 45
    for text in (PLAN, CHECKLIST):
        for stated in ("900 s", "1500 s", "835 s", "1455 s"):
            assert stated in text, stated
    assert "45-minute window" in CHECKLIST and "45-minute window" in PLAN and "2355 s" in CHECKLIST
    clock = CLOCK.read_text(encoding="utf-8")
    assert "FORWARD_BUDGET=900" in clock and "ROLLBACK_BUDGET=1500" in clock


def test_the_host_checks_script_is_still_read_only_apart_from_its_archive_and_calls_no_other_bounded_runner():
    code = "\n".join(line for line in CHECK.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    assert "docker_migration_clock.sh" in code and "left" in code
    assert code.count('"${DOCKER[@]}"') == 2                          # `save` (own timeout) and dk (timeout -k)


def test_the_hashes_the_operator_is_told_to_check_are_the_committed_scripts():
    import hashlib

    for script in (CHECK, CLOCK, SCRIPTS / "docker_store_identity.py"):
        digest = hashlib.sha256(script.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert digest in CHECKLIST, f"{script.name}: the checklist's hash is stale; the host copy would be refused"


def test_the_tools_work_from_copies_that_are_not_executable(host, tmp_path):
    # scp does not promise the mode the repository has (git stores these two as 0644, and CI checks them out that way): nothing
    # may depend on the execute bit, including the clock starting itself or the check script calling the clock.
    copy = tmp_path / "docker-migration"
    copy.mkdir()
    for script in (CHECK, CLOCK, SCRIPTS / "docker_store_identity.py"):
        target = copy / script.name
        shutil.copyfile(script, target)
        target.chmod(0o644)
    env = {**host, "CLOCK_DIR": str(tmp_path / "clock2")}

    started, _ = run(copy / "docker_migration_clock.sh", env, "run", "rollback", "step", "10", "true")
    assert started.returncode == 0 and "starting it now" in started.stderr
    assert (Path(env["CLOCK_DIR"]) / "rollback.clock").exists() and "REFUSED" not in clock_log(env, "rollback")   # it really started
    run(copy / "docker_migration_clock.sh", env, "start", "forward", "0")
    spent, _ = run(copy / "docker_store_check.sh", env, "guard", "running", DEADLINE_CLOCK="forward")
    assert spent.returncode == 1 and calls(env) == []
    ok, _ = run(copy / "docker_store_check.sh", env, "guard", "running", DEADLINE_CLOCK="rollback")
    assert ok.returncode == 0


# --- the rollback budget is informational: it never shortens an operation ------------------------------------------


def test_a_rollback_step_keeps_its_full_limit_when_less_of_the_budget_is_left_than_the_limit(host):
    run(CLOCK, host, "start", "rollback", "2")
    # Its own limit is 10 s; the budget has 2 s. The step needs 4 s. It must be allowed all of it.
    done, took = run(CLOCK, host, "run", "rollback", "start-original", "10", "sleep", "4")

    assert done.returncode == 0 and 4 <= took < 9
    assert "TIMEOUT" not in clock_log(host, "rollback")
    assert int(run(CLOCK, host, "left", "rollback")[0].stdout) >= 999999            # "no limit from the clock", never a countdown


def test_a_rollback_step_still_times_out_at_its_own_limit_not_the_budgets(host):
    run(CLOCK, host, "start", "rollback", "100")
    done, took = run(CLOCK, host, "run", "rollback", "start-original", "2", "sleep", "60")

    assert done.returncode == 1 and 2 <= took < 10 and "its 2s limit" in done.stderr


def test_the_rollbacks_waits_keep_their_own_length_whatever_the_budget_while_the_forwards_are_cut(host):
    run(CLOCK, host, "start", "rollback", "2")
    rollback, rollback_took = run(CHECK, host, "wait-docker", "5", FAKE_DOCKER="down", DEADLINE_CLOCK="rollback")
    run(CLOCK, host, "start", "forward", "2")                                  # started now, so it has its 2 s left
    forward, forward_took = run(CHECK, host, "wait-docker", "5", FAKE_DOCKER="down", DEADLINE_CLOCK="forward")

    assert rollback.returncode == 1 and 4 <= rollback_took < 11 and "within 5s" in rollback.stderr      # the whole 5 s (whole-second clock: 4.x)
    assert forward.returncode == 1 and forward_took < 5                                                 # cut to the 2 s left
    assert "within 2s" in forward.stderr or "within 1s" in forward.stderr                             # 1s if a second ticked over


def test_a_rollback_docker_query_is_not_cut_short_by_a_nearly_spent_budget(host):
    run(CLOCK, host, "start", "rollback", "1")
    time.sleep(1.2)
    done, _ = run(CHECK, host, "guard", "running", DEADLINE_CLOCK="rollback", FAKE_HANG="3", DOCKER_TIMEOUT="10")

    assert done.returncode == 0 and "PASS" in done.stdout                         # a 3 s answer inside its own 10 s limit


# --- a reboot is detected by the boot ID -------------------------------------------------------------------------------


def reboot(env: dict[str, str], new_id: str = "boot-B") -> None:
    Path(env["BOOT_ID_FILE"]).write_text(new_id + "\n")


def test_the_clock_records_the_boot_id_it_started_under(host):
    run(CLOCK, host, "start", "forward")

    assert (Path(host["CLOCK_DIR"]) / "forward.clock").read_text().split()[2] == "boot-A"


def test_after_a_reboot_the_forward_clock_refuses_everything_even_though_the_uptime_looks_fine(host, tmp_path):
    marker = tmp_path / "started"
    run(CLOCK, host, "start", "forward")
    assert run(CLOCK, host, "left", "forward")[0].returncode == 0
    reboot(host)                                                           # same uptime arithmetic, a different boot

    left = run(CLOCK, host, "left", "forward")[0]
    ran, _ = run(CLOCK, host, "run", "forward", "step", "10", "touch", str(marker))
    staged = run(CLOCK, host, "stage", "forward", "after-reboot")[0]
    assert left.returncode == 1 and "rebooted" in left.stderr
    assert ran.returncode == 1 and not marker.exists()
    assert staged.returncode == 1 and "rebooted" in staged.stderr and "unknown(host rebooted)" in staged.stdout
    assert run(CHECK, host, "guard", "running", DEADLINE_CLOCK="forward")[0].returncode == 1 and calls(host) == []


def test_after_a_reboot_the_rollback_clock_does_not_refuse_or_shorten_and_reports_the_time_as_unknown(host):
    run(CLOCK, host, "start", "rollback", "100")
    reboot(host)

    done, took = run(CLOCK, host, "run", "rollback", "step", "10", "sleep", "2")
    shown = run(CLOCK, host, "show", "rollback")[0]
    assert done.returncode == 0 and took >= 2 and "unknown(host rebooted)" in done.stdout
    assert run(CLOCK, host, "stage", "rollback", "x")[0].returncode == 0
    assert "unknown(host rebooted)" in shown.stdout
    assert run(CHECK, host, "guard", "running", DEADLINE_CLOCK="rollback")[0].returncode == 0


def test_a_clock_started_where_the_boot_id_cannot_be_read_falls_back_to_the_uptime_check(host):
    env = {**host, "BOOT_ID_FILE": "/nonexistent/boot_id"}
    run(CLOCK, env, "start", "forward")
    clock_file = Path(env["CLOCK_DIR"]) / "forward.clock"
    assert clock_file.read_text().split()[2] == "unknown"
    assert run(CLOCK, env, "left", "forward")[0].returncode == 0
    start, budget, boot = clock_file.read_text().split()
    clock_file.write_text(f"{uptime() + 100000} {budget} {boot}\n")        # started "in the future": uptime went backwards

    assert run(CLOCK, env, "left", "forward")[0].returncode == 1


def test_a_clock_written_before_the_boot_id_existed_still_loads_by_uptime(host):
    clock_dir = Path(host["CLOCK_DIR"])
    clock_dir.mkdir()
    (clock_dir / "forward.clock").write_text(f"{uptime()} 900\n")           # the earlier two-field format

    assert 880 <= int(run(CLOCK, host, "left", "forward")[0].stdout) <= 900
