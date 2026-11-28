"""Checks on .github/workflows/deploy-oci.yml.

The workflow only runs when someone pushes a deploy tag, so these tests are the
only thing that catches a change which weakens it. They read the file and run
nothing against a real server.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "deploy-oci.yml"


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


@pytest.fixture(scope="module")
def steps(workflow):
    return {step["name"]: step for step in workflow["jobs"]["deploy"]["steps"]}


@pytest.fixture(scope="module")
def deploy_script(steps) -> str:
    return steps["Deploy through SSH"]["run"]


@pytest.fixture(scope="module")
def remote_script(deploy_script) -> str:
    body = re.search(r"<<'REMOTE'\n(.*?)\n\s*REMOTE\s*$", deploy_script, re.DOTALL)
    assert body, "the remote script heredoc is missing or not closed at column 0"
    return body.group(1) + "\n"


@pytest.fixture(scope="module")
def verify_script(steps) -> str:
    return steps["Verify public HTTPS endpoint"]["run"]


def test_it_still_runs_only_for_deploy_tags(workflow):
    trigger = workflow.get("on", workflow.get(True))

    assert trigger == {"push": {"tags": ["deploy-oci-*"]}}


def test_the_steps_run_in_order_and_the_summary_comes_last(workflow):
    names = [step["name"] for step in workflow["jobs"]["deploy"]["steps"]]

    assert names == ["Deploy through SSH", "Verify public HTTPS endpoint", "Summary"]


def test_no_step_can_run_after_a_failure_or_ignore_one(workflow):
    # A success message must not appear when an earlier check failed.
    for step in workflow["jobs"]["deploy"]["steps"]:
        assert "if" not in step, step["name"]
        assert "continue-on-error" not in step, step["name"]
    assert "continue-on-error" not in workflow["jobs"]["deploy"]


def test_success_is_not_reported_before_the_checks_have_passed(remote_script, steps):
    assert "Deployment successful" not in remote_script
    assert not re.search(r"^\s*exit 0\b", remote_script, re.MULTILINE)
    assert "Deployment verified" in steps["Summary"]["run"]
    assert "Deployment verified" not in remote_script


# --- the VM checks ------------------------------------------------------------


def test_the_vm_checks_that_port_8000_is_private(remote_script):
    assert 'docker compose port api 8000' in remote_script
    assert '"127.0.0.1:8000"' in remote_script
    assert "ss -ltnH" in remote_script
    assert "non-loopback" in remote_script


def test_the_vm_checks_local_health_and_the_root_endpoint(remote_script):
    assert "http://127.0.0.1:8000/health" in remote_script
    assert "http://127.0.0.1:8000/" in remote_script


def test_a_failed_health_wait_still_fails_the_deploy(remote_script):
    assert 'if [ "$healthy" != true ]' in remote_script
    after = remote_script.split('if [ "$healthy" != true ]', 1)[1]
    assert "exit 1" in after.split("fi", 1)[0]


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash on this machine")
def test_the_scripts_are_valid_bash(deploy_script, remote_script, verify_script):
    # Through stdin: on Windows `bash` can be WSL, which cannot open a Windows path.
    for name, script in (("deploy", deploy_script), ("remote", remote_script), ("verify", verify_script)):
        # Bytes, so Windows does not turn the newlines into CRLF.
        done = subprocess.run(["bash", "-n"], input=script.encode(), capture_output=True)
        assert done.returncode == 0, f"{name}: {done.stderr.decode(errors='replace')}"


# --- the public checks --------------------------------------------------------


def test_the_public_checks_verify_the_certificate(verify_script):
    assert not re.search(r"(^|\s)(-k|--insecure)(\s|$)", verify_script)
    assert "--proto '=https'" in verify_script


def test_the_public_checks_cover_the_gateway(verify_script):
    assert '"$BASE/health"' in verify_script
    assert '"$BASE/"' in verify_script
    assert '"$BASE/health/provider"' in verify_script
    assert '!= "401"' in verify_script
    assert '!= "301"' in verify_script
    assert ':8000/health' in verify_script


def test_an_http_error_on_port_8000_is_not_treated_as_closed(verify_script):
    # A 4xx or 5xx is an answer. Only connection refused (curl 7) or a
    # timeout (curl 28) means the port is closed.
    assert '[ "$http_code" != "000" ]' in verify_script
    assert '"$curl_status" -ne 7' in verify_script
    assert '"$curl_status" -ne 28' in verify_script
    assert "if curl --silent --max-time 5 --output /dev/null" not in verify_script


def test_the_running_commit_must_be_the_selected_one(remote_script):
    assert 'RUNNING="$(git rev-parse HEAD)"' in remote_script
    assert '"$RUNNING" != "$DEPLOY_SHA"' in remote_script


def test_the_public_checks_use_no_credentials_and_write_nothing(steps, verify_script):
    env = steps["Verify public HTTPS endpoint"]["env"]
    assert set(env) == {"OCI_HOST"}

    assert not re.search(r"-u\s|--user|Authorization|-X\s|--request|--data|-d\s|--upload|-T\s", verify_script)
    for write_route in ("/files", "/workflows", "/calendar", "/tasks", "/trello"):
        assert f"$BASE{write_route}" not in verify_script


# --- what must not be weakened or automated -----------------------------------


def test_ssh_host_verification_is_still_strict(deploy_script):
    assert "StrictHostKeyChecking=yes" in deploy_script
    assert "StrictHostKeyChecking=no" not in deploy_script
    assert "UserKnownHostsFile" in deploy_script
    assert "BatchMode=yes" in deploy_script


def test_secrets_are_not_printed(workflow):
    text = WORKFLOW.read_text()
    # Only referenced through env:, never echoed or set -x'd.
    assert not re.search(r"echo[^\n]*\$\{?OCI_(SSH_PRIVATE_KEY|KNOWN_HOSTS)", text)
    assert not re.search(r"^\s*set -[a-z]*x", text, re.MULTILINE)


def test_the_workflow_does_not_change_nginx_the_firewall_or_certificates(remote_script, verify_script):
    # Those are explicit operator steps (docs/DEPLOYMENT.md).
    for script in (remote_script, verify_script):
        for forbidden in ("systemctl", "certbot", "ufw", "iptables", "nft ", "/etc/nginx", "/etc/letsencrypt", ".htpasswd"):
            assert forbidden not in script, forbidden


def test_the_deploy_step_is_still_restricted_to_the_api_service(remote_script):
    assert "docker compose up -d --no-deps api" in remote_script
    assert "docker compose down" not in remote_script
