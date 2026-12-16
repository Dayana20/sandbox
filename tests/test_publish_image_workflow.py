"""Policy and behavioral tests for the immutable GHCR release pipeline."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml  # type: ignore[import-untyped]


ROOT = Path(__file__).parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "publish-image.yml"
WORKFLOW_TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW = yaml.safe_load(WORKFLOW_TEXT)


def trigger() -> dict:
    return WORKFLOW.get("on", WORKFLOW.get(True))


def steps(job: str) -> list[dict]:
    return WORKFLOW["jobs"][job]["steps"]


def named_steps(job: str) -> dict[str, dict]:
    return {step["name"]: step for step in steps(job)}


def step_names(job: str) -> list[str]:
    return [step["name"] for step in steps(job)]


def _fake_executable(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _run_bash(script: str, tmp_path: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    if not shutil.which("bash"):
        pytest.skip("bash is required for workflow behavioral tests")
    env = os.environ.copy()
    env.update(environment)
    env["PATH"] = f"{tmp_path}{os.pathsep}{env['PATH']}"
    # Never the surrounding runner's file, which is already set on GitHub.
    env["GITHUB_OUTPUT"] = environment.get("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    return subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_only_an_explicit_manual_dispatch_can_start_publishing():
    assert set(trigger()) == {"workflow_dispatch"}
    assert set(trigger()["workflow_dispatch"]["inputs"]) == {"release_sha"}
    assert "pull_request" not in trigger()
    assert "push" not in trigger()
    assert "deploy-oci-" not in WORKFLOW_TEXT
    assert "deploy-oci.yml" not in WORKFLOW_TEXT


def test_untrusted_input_is_environment_data_and_is_validated_before_checkout():
    authorize = named_steps("validate")["Validate input and authorize current branch tip"]
    assert authorize["env"]["REQUESTED_SHA"] == "${{ inputs.release_sha }}"
    assert authorize["env"]["DISPATCH_SHA"] == "${{ github.sha }}"
    assert "${{ inputs.release_sha }}" not in authorize["run"]
    assert "^[0-9a-f]{40}$" in authorize["run"]
    assert step_names("validate").index(authorize["name"]) < step_names("validate").index(
        "Checkout authorized revision without persisted credentials"
    )


@pytest.mark.parametrize(
    "requested",
    [
        "not-a-sha",
        "A" * 40,
        "a" * 39,
        "a" * 41,
        "$(touch injected)",
        "a" * 40 + "; touch injected",
        "a" * 39 + "\nwhoami",
    ],
)
def test_malformed_and_malicious_release_input_is_rejected_behaviorally(
    tmp_path: Path, requested: str
):
    _fake_executable(tmp_path / "gh", "touch gh-was-called\nprintf '%s\\n' \"$FAKE_BRANCH_SHA\"\n")
    result = _run_bash(
        named_steps("validate")["Validate input and authorize current branch tip"]["run"],
        tmp_path,
        REQUESTED_SHA=requested,
        DISPATCH_SHA="b" * 40,
        FAKE_BRANCH_SHA="b" * 40,
        GITHUB_REPOSITORY="owner/repository",
        AUTHORIZED_BRANCH="hw3-milestone2",
    )
    assert result.returncode != 0
    assert not (tmp_path / "injected").exists()
    assert not (tmp_path / "gh-was-called").exists()


def test_incorrect_authorized_commit_is_rejected_behaviorally(tmp_path: Path):
    _fake_executable(tmp_path / "gh", "printf '%s\\n' \"$FAKE_BRANCH_SHA\"\n")
    result = _run_bash(
        named_steps("validate")["Validate input and authorize current branch tip"]["run"],
        tmp_path,
        REQUESTED_SHA="a" * 40,
        DISPATCH_SHA="a" * 40,
        FAKE_BRANCH_SHA="b" * 40,
        GITHUB_REPOSITORY="owner/repository",
        AUTHORIZED_BRANCH="hw3-milestone2",
    )
    assert result.returncode != 0
    assert "not the current" in result.stdout + result.stderr


def test_requested_commit_must_match_dispatch_commit_behaviorally(tmp_path: Path):
    _fake_executable(tmp_path / "gh", "touch gh-was-called\nprintf '%s\\n' \"$FAKE_BRANCH_SHA\"\n")
    result = _run_bash(
        named_steps("validate")["Validate input and authorize current branch tip"]["run"],
        tmp_path,
        REQUESTED_SHA="a" * 40,
        DISPATCH_SHA="b" * 40,
        FAKE_BRANCH_SHA="a" * 40,
        GITHUB_REPOSITORY="owner/repository",
        AUTHORIZED_BRANCH="hw3-milestone2",
    )
    assert result.returncode != 0
    assert "dispatch commit" in result.stdout + result.stderr
    assert not (tmp_path / "gh-was-called").exists()


def test_branch_change_during_approval_is_rejected_behaviorally(tmp_path: Path):
    _fake_executable(tmp_path / "gh", "printf '%s\\n' \"$FAKE_BRANCH_SHA\"\n")
    requested = "a" * 40
    preflight = _run_bash(
        named_steps("validate")["Validate input and authorize current branch tip"]["run"],
        tmp_path,
        REQUESTED_SHA=requested,
        DISPATCH_SHA=requested,
        FAKE_BRANCH_SHA=requested,
        GITHUB_REPOSITORY="owner/repository",
        AUTHORIZED_BRANCH="hw3-milestone2",
    )
    assert preflight.returncode == 0

    stale = _run_bash(
        named_steps("publish")["Reject stale release after approval"]["run"],
        tmp_path,
        RELEASE_SHA=requested,
        FAKE_BRANCH_SHA="b" * 40,
        GITHUB_REPOSITORY="owner/repository",
        AUTHORIZED_BRANCH="hw3-milestone2",
    )
    assert stale.returncode != 0
    assert "changed during approval" in stale.stdout + stale.stderr


def test_permissions_and_job_boundaries_isolate_package_write_credentials():
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert WORKFLOW["jobs"]["validate"]["permissions"] == {"contents": "read"}
    assert WORKFLOW["jobs"]["build_and_test"]["permissions"] == {"contents": "read"}
    assert WORKFLOW["jobs"]["publish"]["permissions"] == {
        "contents": "read",
        "packages": "write",
    }
    assert WORKFLOW["jobs"]["publish"]["environment"] == "ghcr-publishing"
    assert not any("checkout" in step.get("uses", "") for step in steps("publish"))
    assert WORKFLOW_TEXT.count("secrets.GITHUB_TOKEN") == 1
    for job in ("validate", "build_and_test"):
        assert "packages" not in WORKFLOW["jobs"][job]["permissions"]
        for step in steps(job):
            if "checkout" in step.get("uses", ""):
                assert step["with"]["persist-credentials"] is False


def test_required_failures_and_smoke_failures_gate_publication(tmp_path: Path):
    assert WORKFLOW["jobs"]["build_and_test"]["needs"] == "validate"
    assert WORKFLOW["jobs"]["publish"]["needs"] == "build_and_test"
    for job in WORKFLOW["jobs"].values():
        assert "continue-on-error" not in job
        assert all("continue-on-error" not in step for step in job["steps"])

    _fake_executable(tmp_path / "python", "exit 37\n")
    failed_test = _run_bash(
        named_steps("validate")["Run required tests"]["run"], tmp_path
    )
    assert failed_test.returncode == 37

    _fake_executable(
        tmp_path / "docker",
        """
if [ "$1 $2" = "image inspect" ]; then
  case "$*" in
    *Architecture*) printf 'amd64\\n' ;;
    *ExposedPorts*) printf '{"8000/tcp":{}}\\n' ;;
    *revision*) printf '%s\\n' "$RELEASE_SHA" ;;
    *source*) printf '%s\\n' "$SOURCE" ;;
    *) printf '%s\\n' "$IMAGE_ID" ;;
  esac
elif [ "$1" = run ]; then
  exit 23
fi
""",
    )
    smoke = _run_bash(
        named_steps("build_and_test")["Smoke test exact release image"]["run"],
        tmp_path,
        IMAGE="ghcr.io/owner/repo:test",
        IMAGE_ID="sha256:" + "1" * 64,
        RELEASE_SHA="a" * 40,
        SOURCE="https://github.com/owner/repo",
        TARGET_ARCHITECTURE="amd64",
        GITHUB_RUN_ID="1",
        GITHUB_RUN_ATTEMPT="1",
    )
    assert smoke.returncode != 0


def test_build_once_archive_transfer_and_identity_checks_precede_push():
    build_steps = steps("build_and_test")
    builds = [s for s in build_steps if s.get("uses", "").startswith("docker/build-push-action@")]
    assert len(builds) == 1
    assert builds[0]["with"]["load"] is True
    assert builds[0]["with"]["push"] is False
    assert "docker save" in named_steps("build_and_test")["Export tested image and identity evidence"]["run"]
    assert "sha256sum" in named_steps("build_and_test")["Export tested image and identity evidence"]["run"]
    publish_scripts = "\n".join(step.get("run", "") for step in steps("publish"))
    assert not re.search(r"\bdocker\s+(?:build|buildx\s+build)\b", publish_scripts)
    assert "docker load" in publish_scripts
    assert "Loaded image ID does not match" in publish_scripts
    upload = named_steps("build_and_test")["Upload tested image artifact"]
    assert upload["with"]["retention-days"] == 7
    evidence = named_steps("build_and_test")["Export tested image and identity evidence"]["run"]
    assert '"build_github_actions_run_id"' in evidence
    assert '"build_github_actions_run_attempt"' in evidence


@pytest.mark.parametrize(
    ("push_line", "registry_config", "expected_success"),
    [
        ("tag: digest: not-a-digest size: 1", "sha256:" + "1" * 64, False),
        ("tag: digest: sha256:" + "2" * 64 + " size: 1", "sha256:" + "3" * 64, False),
        ("tag: digest: sha256:" + "2" * 64 + " size: 1", "sha256:" + "1" * 64, True),
    ],
)
def test_registry_digest_and_config_identity_are_validated_behaviorally(
    tmp_path: Path, push_line: str, registry_config: str, expected_success: bool
):
    _fake_executable(
        tmp_path / "docker",
        """
if [ "$1" = push ]; then
  printf '%s\\n' "$FAKE_PUSH_LINE"
elif [ "$1 $2 $3" = "buildx imagetools inspect" ]; then
  printf '{"config":{"digest":"%s"}}\\n' "$FAKE_REGISTRY_CONFIG"
else
  exit 90
fi
""",
    )
    _fake_executable(tmp_path / "gh", "printf '%s\\n' \"$FAKE_BRANCH_SHA\"\n")
    release_sha = "a" * 40
    result = _run_bash(
        named_steps("publish")["Push verified image and validate registry identity"]["run"],
        tmp_path,
        IMAGE="ghcr.io/owner/repo:test",
        IMAGE_ID="sha256:" + "1" * 64,
        REPOSITORY="ghcr.io/owner/repo",
        RELEASE_SHA=release_sha,
        FAKE_BRANCH_SHA=release_sha,
        GITHUB_REPOSITORY="owner/repo",
        AUTHORIZED_BRANCH="hw3-milestone2",
        FAKE_PUSH_LINE=push_line,
        FAKE_REGISTRY_CONFIG=registry_config,
    )
    assert (result.returncode == 0) is expected_success


def test_oci_labels_tag_and_manifest_bind_artifact_identity():
    metadata = named_steps("build_and_test")["Derive immutable image metadata"]["run"]
    assert "${GITHUB_REPOSITORY,,}" in metadata
    assert 'tag="sha-${RELEASE_SHA}-run-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"' in metadata
    assert ":latest" not in WORKFLOW_TEXT.lower()
    labels = named_steps("build_and_test")["Build release image once"]["with"]["labels"]
    assert "org.opencontainers.image.source=" in labels
    assert "org.opencontainers.image.revision=" in labels
    manifest = named_steps("publish")["Create release manifest"]["run"]
    for field in (
        "git_commit_sha",
        "image_id",
        "image_archive_sha256",
        "image_digest",
        "image_reference",
        "registry_config_digest",
        "target_architecture",
        "build_github_actions_run_id",
        "build_github_actions_run_attempt",
        "publication_github_actions_run_id",
        "publication_github_actions_run_attempt",
        "smoke_test_result",
    ):
        assert f'"{field}"' in manifest


def test_all_publish_workflow_actions_are_pinned_to_full_commit_shas():
    for job in WORKFLOW["jobs"].values():
        for step in job["steps"]:
            if uses := step.get("uses"):
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), uses


def test_compatibility_choices_and_partner_references_are_preserved():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime = (ROOT / "requirements-runtime.txt").read_text(encoding="utf-8")
    assert re.fullmatch(
        r"FROM python:3\.14\.10-slim-trixie@sha256:[0-9a-f]{64} AS dependency-builder",
        dockerfile.splitlines()[0],
    )
    assert "uvicorn[standard]==0.54.0" in runtime
    assert len(re.findall(r" @ git\+https://", runtime)) == 5
    for reference in ("0.2.0", "v0.1.0", "team5-calendar-v0.2.0", "issue-tracker-contract-v1.1.0", "team-4-issue-tracker-trello-v1.2.0"):
        assert f"@{reference}" in runtime
    assert "python -m mypy ." in WORKFLOW_TEXT


def test_partner_provenance_accepts_reviewed_sources_and_rejects_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    module_path = ROOT / "scripts" / "verify_partner_provenance.py"
    spec = importlib.util.spec_from_file_location("partner_provenance", module_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    requirements = ROOT / "requirements-runtime.txt"

    def reviewed_distribution(name: str) -> SimpleNamespace:
        commit = module.PARTNERS[name]["source_commit"]
        return SimpleNamespace(
            read_text=lambda _filename: json.dumps(
                {"vcs_info": {"commit_id": commit}}
            )
        )

    monkeypatch.setattr(module, "distribution", reviewed_distribution)
    assert set(module.verify(requirements)) == set(module.PARTNERS)

    def drifted_distribution(name: str) -> SimpleNamespace:
        commit = "f" * 40 if name == "calendar-contract" else module.PARTNERS[name]["source_commit"]
        return SimpleNamespace(
            read_text=lambda _filename: json.dumps(
                {"vcs_info": {"commit_id": commit}}
            )
        )

    monkeypatch.setattr(module, "distribution", drifted_distribution)
    with pytest.raises(RuntimeError, match="calendar-contract"):
        module.verify(requirements)


def test_unexpected_remote_reference_fails_before_installation(
    monkeypatch: pytest.MonkeyPatch,
):
    module_path = ROOT / "scripts" / "verify_partner_provenance.py"
    spec = importlib.util.spec_from_file_location("partner_remote_provenance", module_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def unexpected_remote(command: list[str], **_kwargs: object) -> SimpleNamespace:
        package = next(
            expected
            for expected in module.PARTNERS.values()
            if expected["repository"] == command[-2]
        )
        reference = (
            "f" * 40
            if package["tag"] == "v0.1.0"
            else package["reference_object"]
        )
        return SimpleNamespace(returncode=0, stdout=f"{reference}\t{command[-1]}\n")

    monkeypatch.setattr(module.subprocess, "run", unexpected_remote)
    monkeypatch.setattr(
        module,
        "distribution",
        lambda _name: pytest.fail("remote-only gate imported installed packages"),
    )
    with pytest.raises(RuntimeError, match="calendar-contract"):
        module.verify_remote_references(ROOT / "requirements-runtime.txt")


def test_remote_reference_gate_precedes_dependency_installation():
    for workflow_path, job_name, install_name in (
        (WORKFLOW_PATH, "validate", "Install dependencies"),
        (ROOT / ".github" / "workflows" / "ci.yml", "test", "Install dependencies"),
    ):
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        names = [step["name"] for step in workflow["jobs"][job_name]["steps"]]
        assert names.index("Verify partner remote references before installation") < names.index(
            install_name
        )

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.index("--remote-only") < dockerfile.index("RUN pip install")
    assert dockerfile.index("RUN pip install") < dockerfile.index("--output /opt/partner-provenance.json")


def test_dockerignore_excludes_nested_sensitive_and_cache_files_behaviorally(tmp_path: Path):
    docker = shutil.which("docker")
    required = os.environ.get("REQUIRE_DOCKER_CONTEXT_TESTS") == "1"
    if not docker:
        if required:
            pytest.fail("Docker is required for build-context exclusion tests")
        pytest.skip("Docker is unavailable")

    shutil.copy2(ROOT / ".dockerignore", tmp_path / ".dockerignore")
    (tmp_path / "app" / "nested" / "__pycache__").mkdir(parents=True)
    (tmp_path / "app" / "auth").mkdir(parents=True)
    (tmp_path / "app" / "allowed.py").write_text("ALLOWED = True\n", encoding="utf-8")
    included_source = {
        "app/auth/tokens.py": "def issue_token(): return 'synthetic'\n",
        "app/auth/credentials.py": "class Credentials: pass\n",
    }
    for relative, content in included_source.items():
        (tmp_path / relative).write_text(content, encoding="utf-8")
    synthetic = {
        "app/nested/.env.production": "SYNTHETIC_ONLY=1\n",
        "app/nested/private.pem": "synthetic private key\n",
        "app/nested/access-token.json": "{\"token\": \"synthetic\"}\n",
        "app/nested/credentials.json": "{}\n",
        "app/nested/__pycache__/secret.pyc": "synthetic bytecode\n",
    }
    for relative, content in synthetic.items():
        path = tmp_path / relative
        path.write_text(content, encoding="utf-8")
    checks = " && ".join(f"test ! -e /context/{path}" for path in synthetic)
    source_checks = " && ".join(
        f"test -f /context/{path}" for path in included_source
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.14.10-slim-trixie@sha256:080b4f1282edb604b21e61dfca35d1d215ed6cd1c17de27ccfc34e6fadc4ee49\n"
        "COPY . /context\n"
        f"RUN test -f /context/app/allowed.py && {source_checks} && {checks}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [docker, "build", "--no-cache", "--progress=plain", str(tmp_path)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_ci_covers_milestone2_without_expanding_live_provider_secrets():
    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    ci = yaml.safe_load(ci_text)
    ci_trigger = ci.get("on", ci.get(True))
    assert "hw3-milestone2" in ci_trigger["push"]["branches"]
    assert "hw3-milestone2" in ci_trigger["pull_request"]["branches"]
    assert "hw2-milestone3" in ci_trigger["push"]["branches"]
    assert "hw3-milestone1" in ci_trigger["push"]["branches"]
    conformance_if = ci["jobs"]["conformance"]["if"]
    assert "hw2-milestone3" in conformance_if
    assert "hw3-milestone1" in conformance_if
    assert "hw3-milestone2" not in conformance_if
    assert "mypy ." in ci_text


def test_publication_installs_the_cli_client_exactly_as_ci_does():
    # Run 46987872787 failed at mypy (rich, keyring missing): ci.yml installed the CLI client
    # and the publishing validation did not. Installed after the provenance check, before the tests.
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    ci_step = next(s for s in ci["jobs"]["test"]["steps"] if s.get("name") == "Install the CLI client")
    names = step_names("validate")

    assert named_steps("validate")["Install the CLI client"]["run"] == ci_step["run"]
    assert names.index("Verify partner dependency provenance") < names.index("Install the CLI client")
    assert names.index("Install the CLI client") < names.index("Run required tests")
    assert names.index("Install the CLI client") < names.index("Check types")


def test_both_image_jobs_use_the_classic_store_before_touching_an_image():
    # Run 46992994526: on the runner's containerd store the local image ID is the manifest digest, so the
    # registry check (configuration digest == tested image ID) failed after a correct push.
    for job, first_image_step in (("build_and_test", "Set up Docker Buildx"),
                                  ("publish", "Verify and load tested image without rebuilding")):
        names = step_names(job)
        assert names.index("Use the classic Docker image store") < names.index(first_image_step)
        run = named_steps(job)["Use the classic Docker image store"]["run"]
        assert '["containerd-snapshotter"] = False' in run
        assert "systemctl restart docker" in run
        assert "io.containerd.snapshotter" in run and "exit 1" in run  # refuses if the switch did not take
    # The identity check itself is unchanged.
    push = named_steps("publish")["Push verified image and validate registry identity"]["run"]
    assert '[ "$registry_config" != "$IMAGE_ID" ]' in push


def test_publication_smoke_tests_the_slack_bot_in_the_same_image():
    # The release tool starts the bot only from an image labelled org.docstore.slack-bot=1, so publication proves
    # the label and a working bot together, as uid 10001, without any real secret.
    smoke = named_steps("build_and_test")["Smoke test exact release image"]["run"]
    assert '{{index .Config.Labels "org.docstore.slack-bot"}}\')" = "1" ]' in smoke
    assert 'python -c "import docbot.app, documentagent.http"' in smoke
    assert "docbot.app:create_app --factory" in smoke and "--env DOCBOT_DEV_SIGN_IN=1" in smoke
    assert '[ "$(docker exec "$slack" id -u)" = "10001" ]' in smoke
    assert 'json.load(open("slack-health.json")) == {"status": "ok"}' in smoke
    assert smoke.index("slack-health.json") < smoke.index("Image ID changed during smoke testing")
    # Every container the step starts is removed on exit, the bot's included.
    assert """trap 'docker rm --force "$container" "$agent" "$slack" >/dev/null 2>&1 || true' EXIT""" in smoke
    # No real Slack secret: a throwaway one generated in the step, and local sign-in.
    assert 'SLACK_SIGNING_SECRET="smoke-$(date +%s%N)"' in smoke and "secrets." not in smoke


def test_publication_checks_every_installed_requirement_in_the_exact_image():
    # Importing a module proves that module only. Run 47015776035's missing `rich` was a direct import (the test above
    # and tests/test_slack_deployment.py catch it); pip check covers what the installed distributions need in turn,
    # such as rich's markdown-it-py and pygments, in the image that is published.
    smoke = named_steps("build_and_test")["Smoke test exact release image"]["run"]
    check = 'docker run --rm "$IMAGE" python -m pip --no-cache-dir check'
    assert check in smoke
    assert smoke.index("set -euo pipefail") < smoke.index(check) < smoke.index("Image ID changed during smoke testing")
    assert "|| true" not in smoke.split(check, 1)[1].splitlines()[0]  # a failure fails the step


def test_publication_installs_the_slack_bot_exactly_as_ci_does():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    ci_step = next(s for s in ci["jobs"]["test"]["steps"] if s.get("name") == "Install the Slack bot")
    names = step_names("validate")
    assert named_steps("validate")["Install the Slack bot"]["run"] == ci_step["run"]
    assert names.index("Verify partner dependency provenance") < names.index("Install the Slack bot") < names.index("Check types")
