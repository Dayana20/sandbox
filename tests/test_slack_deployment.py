"""The optional Slack bot as a release service: packaging, Compose, the env file and the release tool.

The bot is the same immutable image as the API and the agent, started as a third process only when the release tool is
given its env file (--slack-env) and only from an image labelled org.docstore.slack-bot=1. Without the env file the
release is exactly the two services it was before, and any bot container left from an earlier release is removed.
"""

from __future__ import annotations

import ast
import ipaddress
import sys
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

import scripts.deploy_release as release
from scripts.deploy_release import DeploymentConfig, DeploymentError, finalize_release, rebaseline_release, record_external_failure
from tests import test_digest_deployment as base
from tests.test_digest_deployment import REFERENCE, RUNTIME_ENV, FakeDockerRunner, host_deploy, succeeds

ROOT = Path(__file__).resolve().parent.parent
deployment = base.deployment

LAB = "https://syncflow-m2-lab-61202.duckdns.org"
PRODUCTION = "https://syncflow.duckdns.org"
SIGNING = "s" * 24
BOT_SECRET = "b" * 40


def runtime_text(origin: str = LAB, signing: str = SIGNING, bot: str = BOT_SECRET, sign_in: str = "1") -> str:
    return (RUNTIME_ENV + f"PRODUCTION_SLACK_SIGN_IN={sign_in}\nPRODUCTION_AUTH_ORIGIN={origin}\n"
            f"FORWARDED_ALLOW_IPS=172.19.0.1,10.254.254.3\nSLACK_SIGNING_SECRET={signing}\nSLACK_BOT_API_SECRET={bot}\n")


def slack_text(origin: str = LAB, **extra: str) -> str:
    values = {"SLACK_SIGNING_SECRET": SIGNING, "SLACK_BOT_API_SECRET": BOT_SECRET,
              "DOCBOT_API_URL": origin, "DOCBOT_AGENT_URL": origin + "/agent", **extra}
    return "".join(f"{key}={value}\n" for key, value in values.items())


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


def with_slack(config: DeploymentConfig, tmp_path: Path, *, runtime: str | None = None, slack: str | None = None) -> DeploymentConfig:
    write(config.runtime_env_path, runtime if runtime is not None else runtime_text())
    path = write(tmp_path / "slack.env", slack if slack is not None else slack_text())
    return replace(config, slack_env_path=path, slack_port=18002)


def slack_runner(config: DeploymentConfig) -> FakeDockerRunner:
    runner = FakeDockerRunner()
    runner.slack_capable = True
    runner.legacy_env = [line for line in config.runtime_env_path.read_text().splitlines() if line]
    return runner


def known_good(config: DeploymentConfig) -> dict:
    import json
    return json.loads((config.state_dir / "known-good.json").read_text())


# --- packaging ------------------------------------------------------------------------------------------------------


def test_the_image_carries_the_bot_and_says_so():
    # Publication run 47015776035 failed because the image lacked `rich`; it is pinned now (the next test), so the bot
    # is packaged again. The release tool starts the bot only from an image with this label.
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY clients/slack/docbot ./docbot" in dockerfile
    assert "COPY clients/cli/documentagent ./documentagent" in dockerfile
    assert f'LABEL {release.SLACK_IMAGE_LABEL}="1"' in dockerfile
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!clients/slack/docbot/**" in ignore and "!clients/cli/documentagent/**" in ignore
    assert not any(line.startswith("!clients/") and "tests" in line for line in ignore)  # tests stay out of the image
    assert not any(line.startswith("!clients/") and line.endswith(".toml") for line in ignore)


def _runtime_pins() -> dict[str, str]:
    return {line.split("==")[0].split("[")[0].strip().lower(): line.split("==")[1].strip() for line in
            (ROOT / "requirements-runtime.txt").read_text(encoding="utf-8").splitlines()
            if "==" in line and not line.lstrip().startswith("#")}


def _bot_import_closure() -> tuple[set[str], set[str], set[str]]:
    """Every docbot/documentagent module the bot reaches, followed import by import; every third-party package those
    modules import; and those of them that requirements-runtime.txt does not pin."""
    roots = {"docbot": ROOT / "clients" / "slack" / "docbot", "documentagent": ROOT / "clients" / "cli" / "documentagent"}
    pinned = set(_runtime_pins())

    def path_of(module: str) -> Path | None:
        package, _, rest = module.partition(".")
        base = roots[package]
        for candidate in ((base / (rest.replace(".", "/") + ".py")) if rest else None, base / rest.replace(".", "/") / "__init__.py"):
            if candidate is not None and candidate.is_file():
                return candidate
        return None

    todo = ["docbot." + path.stem for path in roots["docbot"].glob("*.py") if path.stem != "__init__"]
    seen: set[str] = set()
    third_party: set[str] = set()
    missing: set[str] = set()
    while todo:
        module = todo.pop()
        path = path_of(module)
        if module in seen or path is None:
            continue
        seen.add(module)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top in roots:
                    todo.append(name)
                elif top not in sys.stdlib_module_names:
                    third_party.add(top)
                    if top.lower() not in pinned:
                        missing.add(top)
    return seen, third_party, missing


def test_the_bot_needs_no_dependency_the_image_does_not_pin():
    # An earlier version of this test listed four CLI modules by hand and missed documentagent.formatter, so run
    # 47015776035 found the missing `rich` at publication. The closure is now followed import by import: everything the
    # bot imports outside the standard library is pinned. rich's own requirements are checked in the built image by
    # publish-image.yml's `pip check`; this test cannot see them.
    seen, third_party, missing = _bot_import_closure()
    assert "documentagent.formatter" in seen
    assert missing == set()
    assert "rich" in third_party
    assert "keyring" not in third_party  # the CLI's credential store is not on the bot's path, so it is not installed
    assert "keyring" not in _runtime_pins()


def test_the_rich_pin_is_one_the_cli_accepts():
    # The image runs documentagent.formatter with the pinned rich; CI tests the CLI with whatever its pyproject allows.
    from packaging.requirements import Requirement

    cli = tomllib.loads((ROOT / "clients" / "cli" / "pyproject.toml").read_text(encoding="utf-8"))
    wanted = next(Requirement(item) for item in cli["project"]["dependencies"] if Requirement(item).name == "rich")
    pinned = _runtime_pins()["rich"]
    assert pinned == "15.0.0"
    assert wanted.specifier.contains(pinned)


# --- Compose --------------------------------------------------------------------------------------------------------


def compose(name: str = "compose.slack.yaml") -> dict:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def test_the_two_service_compose_file_knows_nothing_of_the_bot():
    # Without --slack-env only this file is read, so a release without the bot is byte-for-byte what it was.
    text = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
    assert not any(name in text for name in ("slack-api", "slack-egress", "SLACK_BOT", "docbot", "DOCSTORE_SLACK"))
    assert set(compose("compose.production.yaml")["services"]) == {"api", "agent"}


def test_the_bot_is_an_opt_in_service_on_loopback_and_off_the_database_and_agent_networks():
    file = compose()
    slack = file["services"]["slack"]
    assert set(file["services"]) == {"api", "slack"}  # the overlay adds the bot and changes only the API's network
    assert slack["ports"] == ["127.0.0.1:${DOCSTORE_SLACK_PORT:-8002}:8002"]
    assert slack["user"] == "10001:10001" and slack["read_only"] is True and slack["cap_drop"] == ["ALL"]
    assert "volumes" not in slack and slack["pids_limit"] == 64 and float(slack["cpus"]) <= 0.5
    assert set(slack["networks"]) == release.SLACK_NETWORKS
    assert slack["environment"]["DOCBOT_TOKEN_URL"] == release.SLACK_TOKEN_URL
    assert slack["environment"]["DOCBOT_DEV_SIGN_IN"] == "0"
    assert slack["image"] == compose("compose.production.yaml")["services"]["api"]["image"]  # one digest
    # The API joins slack-api under the name the bot uses, and refuses the bot's address everything else.
    api = file["services"]["api"]
    assert set(api) == {"environment", "networks"}
    assert api["networks"]["slack-api"]["aliases"] == ["execution-api"]
    assert api["environment"] == {"SLACK_BOT_PEER_ADDRESSES": release.SLACK_BOT_ADDRESS}
    assert slack["networks"]["slack-api"]["ipv4_address"] == release.SLACK_BOT_ADDRESS
    assert file["networks"]["slack-api"]["internal"] is True
    release.validate_slack_compose_source(ROOT / "compose.slack.yaml")


def test_the_bots_subnet_and_addresses_do_not_overlap_the_agents():
    networks = compose()["networks"]
    slack_net = ipaddress.ip_network(networks["slack-api"]["ipam"]["config"][0]["subnet"])
    agent_net = ipaddress.ip_network(
        compose("compose.production.yaml")["networks"]["agent-api"]["ipam"]["config"][0]["subnet"])
    assert not slack_net.overlaps(agent_net)
    services = compose()["services"]
    for address in (services["api"]["networks"]["slack-api"]["ipv4_address"],
                    services["slack"]["networks"]["slack-api"]["ipv4_address"]):
        assert ipaddress.ip_address(address) in slack_net


# --- the env file ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", [LAB, PRODUCTION])
def test_a_filled_slack_file_is_accepted_for_the_lab_and_production(deployment, tmp_path, origin):
    config = with_slack(deployment, tmp_path, runtime=runtime_text(origin), slack=slack_text(origin))
    assert release.validate_slack_runtime(config, release.validate_runtime(config))["DOCBOT_API_URL"] == origin


def test_the_template_has_only_the_bots_names_and_no_values():
    text = (ROOT / "infra" / "lab" / "slack.env.example").read_text(encoding="utf-8")
    values = dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))
    assert set(values) == {"SLACK_SIGNING_SECRET", "SLACK_BOT_API_SECRET", "DOCBOT_API_URL", "DOCBOT_AGENT_URL"}
    assert values["SLACK_SIGNING_SECRET"] == values["SLACK_BOT_API_SECRET"] == ""
    assert values["DOCBOT_AGENT_URL"] == values["DOCBOT_API_URL"] + "/agent"


@pytest.mark.parametrize("slack, runtime, message", [
    (slack_text(DATABASE_URL="postgresql+psycopg://x"), None, "not the bot's"),
    (slack_text(DROPBOX_APP_KEY="k"), None, "not the bot's"),
    (slack_text(SLACK_CLIENT_SECRET="c"), None, "not the bot's"),
    (slack_text(DOCBOT_DEV_SIGN_IN="1"), None, "compose.production.yaml sets"),
    (slack_text(DOCBOT_TOKEN_URL="http://127.0.0.1:8000"), None, "compose.production.yaml sets"),
    (slack_text("http://syncflow-m2-lab-61202.duckdns.org"), None, "production origin"),
    (slack_text(PRODUCTION), None, "production origin"),
    (slack_text(DOCBOT_AGENT_URL=LAB + "/other"), None, "/agent"),
    (None, runtime_text(signing="t" * 24), "same SLACK_SIGNING_SECRET"),
    (None, runtime_text(bot="c" * 40), "same SLACK_BOT_API_SECRET"),
    (slack_text(SLACK_BOT_API_SECRET="short"), runtime_text(bot="short"), "at least 32"),
])
def test_an_unsafe_or_inconsistent_slack_file_is_refused(deployment, tmp_path, slack, runtime, message):
    config = with_slack(deployment, tmp_path, runtime=runtime, slack=slack)
    with pytest.raises(DeploymentError, match=message):
        release.validate_slack_runtime(config, release.parse_env_file(config.runtime_env_path))


def test_the_bot_needs_production_sign_in(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runtime = {**release.parse_env_file(config.runtime_env_path), "PRODUCTION_SLACK_SIGN_IN": "0"}
    with pytest.raises(DeploymentError, match="production sign-in"):
        release.validate_slack_runtime(config, runtime)


# --- the release tool -----------------------------------------------------------------------------------------------


def test_without_the_bot_the_release_is_exactly_what_it_was(deployment):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)

    record = known_good(deployment)["compatibility"]
    assert record["services"] == ["api", "agent"] and not any(key.startswith("slack_") for key in record)
    assert not any(part.endswith("compose.slack.yaml") for command in runner.commands for part in command)
    assert "DOCSTORE_SLACK" not in runner.interpolation_contents
    assert next(c for c in runner.commands if "up" in c)[-2:] == ["api", "agent"]
    assert runner.slack_reference is None


def test_with_the_bot_one_digest_runs_three_services_and_all_are_recorded(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runner = slack_runner(config)
    runner.container_kind = "absent"
    ports: list[int] = []
    release.deploy_release(config, runner=runner, readiness=lambda port, _timeout: ports.append(port))
    finalize_release(config, runner=runner)

    assert next(c for c in runner.commands if "up" in c)[-3:] == ["api", "agent", "slack"]
    assert runner.slack_reference == REFERENCE and ports[-3:] == [18000, 18001, 18002]
    assert all(any(part.endswith("compose.slack.yaml") for part in c) for c in runner.commands if "compose" in c)
    assert "DOCSTORE_SLACK_PORT=18002" in runner.interpolation_contents
    good = known_good(config)
    assert good["compatibility"]["services"] == ["api", "agent", "slack"]
    assert good["compatibility"]["slack_configuration_fingerprint"].startswith("hmac-sha256:")
    assert len(good["compatibility"]["slack_compose_file_sha256"]) == 64
    assert good["running"]["companions"]["slack"]["image_reference"] == REFERENCE


def test_an_image_without_the_bot_is_refused_before_anything_is_replaced(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runner = slack_runner(config)
    runner.container_kind = "absent"
    runner.slack_capable = False
    with pytest.raises(DeploymentError, match="does not contain the Slack bot"):
        host_deploy(config, runner)
    assert not any("up" in c for c in runner.commands)


def test_rolling_back_the_first_release_removes_the_bot_with_the_agent(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runner = slack_runner(config)  # a Milestone 1 container is running
    host_deploy(config, runner)
    assert runner.slack_reference == REFERENCE

    record_external_failure(config, "public_https", runner=runner, readiness=succeeds)

    assert runner.container_kind == "legacy_restored"
    assert runner.agent_reference is None and runner.slack_reference is None


def test_a_rendered_compose_with_the_bot_on_the_database_network_is_refused(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runner = slack_runner(config)
    runner.container_kind = "absent"
    runner.slack_rendered_changes = {"networks": {"slack-api": {"ipv4_address": "10.254.254.11"},
                                                  "slack-egress": None, "backend": None}}
    with pytest.raises(DeploymentError, match="slack-api and slack-egress"):
        host_deploy(config, runner)
    assert not any("up" in c for c in runner.commands)


def test_a_bot_container_no_release_recorded_stops_a_release(deployment):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    runner.slack_reference = REFERENCE  # left over
    with pytest.raises(DeploymentError, match="slack"):
        host_deploy(deployment, runner)
    assert not any("up" in c for c in runner.commands)


def test_turning_the_bot_on_and_off_is_a_rebaseline(deployment, tmp_path):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    runner.slack_capable = True
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)

    on = with_slack(deployment, tmp_path)
    on = replace(on, deployment_id="rebaseline-on")
    rebaseline_release(on, known_good(deployment)["compatibility"]["compatibility_id"], runner=runner, readiness=succeeds)
    assert runner.slack_reference == REFERENCE
    assert known_good(on)["compatibility"]["services"] == ["api", "agent", "slack"]

    off = replace(on, slack_env_path=None, deployment_id="rebaseline-off")
    rebaseline_release(off, known_good(on)["compatibility"]["compatibility_id"], runner=runner, readiness=succeeds)
    assert runner.slack_reference is None and runner.agent_reference == REFERENCE
    assert known_good(off)["compatibility"]["services"] == ["api", "agent"]


def test_the_bot_cannot_be_turned_on_for_a_release_whose_image_lacks_it(deployment, tmp_path):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    before = known_good(deployment)

    on = replace(with_slack(deployment, tmp_path), deployment_id="rebaseline-on")
    with pytest.raises(DeploymentError, match="does not contain the Slack bot"):
        rebaseline_release(on, before["compatibility"]["compatibility_id"], runner=runner, readiness=succeeds)
    assert runner.slack_reference is None and known_good(deployment) == before


def test_the_api_must_restrict_the_bots_real_address(deployment, tmp_path):
    config = with_slack(deployment, tmp_path)
    runner = slack_runner(config)
    runner.container_kind = "absent"
    runner.slack_peer_address = "10.254.254.12"  # not the bot
    with pytest.raises(DeploymentError, match="restrict the Slack bot's address"):
        host_deploy(config, runner)
    assert not any("up" in c for c in runner.commands)


@pytest.mark.parametrize("trusted, extra, message", [
    ("172.19.0.1,10.254.254.11", [], "trusts the Slack bot's address"),
    ("172.19.0.1,10.254.254.3", ["SLACK_BOT_PEER_ADDRESSES=10.254.254.11"], "compose.slack.yaml sets"),
])
def test_the_api_may_neither_trust_nor_set_the_bots_address_itself(deployment, tmp_path, trusted, extra, message):
    lines = [line for line in runtime_text().splitlines() if not line.startswith("FORWARDED_ALLOW_IPS=")]
    runtime = "".join(f"{line}{chr(10)}" for line in [*lines, f"FORWARDED_ALLOW_IPS={trusted}", *extra])
    config = with_slack(deployment, tmp_path, runtime=runtime)
    with pytest.raises(DeploymentError, match=message):
        release.validate_slack_runtime(config, release.parse_env_file(config.runtime_env_path))


def test_an_overlay_without_the_apis_restriction_is_refused(tmp_path):
    text = (ROOT / "compose.slack.yaml").read_text(encoding="utf-8").replace(
        "SLACK_BOT_PEER_ADDRESSES: 10.254.254.11", "OTHER: x")
    path = tmp_path / "compose.slack.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(DeploymentError, match="safety control"):
        release.validate_slack_compose_source(path)


def test_the_deployment_workflow_carries_the_overlay_to_the_host():
    workflow = (ROOT / ".github" / "workflows" / "deploy-image-oci.yml").read_text(encoding="utf-8")
    transfer = workflow[workflow.index("Transfer non-secret deployment bundle"):workflow.index("Deploy exact digest without building")]
    assert "compose.production.yaml" in transfer and "compose.slack.yaml" in transfer
    wrapper = (ROOT / "scripts" / "run_digest_deployment.sh").read_text(encoding="utf-8")
    assert '[ -f "$HOME/sandbox/slack.env" ]' in wrapper and '--slack-env "$HOME/sandbox/slack.env"' in wrapper


def test_the_bot_accepts_the_token_address_compose_gives_it():
    # The overlay's DOCBOT_TOKEN_URL and the bot's own check (clients/slack/docbot/config.py) must agree, or the
    # containerised bot refuses to start.
    pytest.importorskip("docbot")
    from docbot.config import BotConfig

    environment = compose()["services"]["slack"]["environment"]
    BotConfig(api_url=LAB, agent_url=LAB + "/agent", signing_secret=SIGNING, bot_api_secret=BOT_SECRET,
              token_url=environment["DOCBOT_TOKEN_URL"]).check()
    assert environment["DOCBOT_TOKEN_URL"] == release.SLACK_TOKEN_URL
