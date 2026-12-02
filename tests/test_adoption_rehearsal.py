"""End-to-end rehearsal of the production adoption: real Terraform, fake OCI.

The version-controlled scripts run unchanged against the repository's fake OCI
API, with copies of the production *.tf files, synthetic identifiers, a
throwaway key and a temporary backend. terraform plan, apply and import here
act only on that fake.

Isolation:
- the environment is built from nothing: a temporary home, and a PATH on which
  neither the real `oci` nor the real `terraform` can be found by name;
- `terraform` and `oci` are launchers that point at the fake API;
  TF_HOME_OVERRIDE keeps the provider away from the real ~/.oci;
- every non-loopback request goes to a local proxy that records and refuses it.

Runs only on Windows with ADOPTION_REHEARSAL=1, Terraform, Git's openssl and an
initialized envs/production (its provider is copied, nothing else is read from
there). Set REHEARSAL_REPORT to a file to collect what was measured.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

from tests import test_terraform_offline_plan as fake_oci

ROOT = Path(__file__).parent.parent
PRODUCTION = ROOT / "infra" / "terraform" / "envs" / "production"
SCRIPTS = ROOT / "infra" / "terraform" / "scripts" / "adoption"
RUNBOOK = ROOT / "docs" / "HW3-M2-ADOPTION-RUNBOOK.md"
PROVIDERS = PRODUCTION / ".terraform" / "providers"

pytestmark = pytest.mark.skipif(
    os.environ.get("ADOPTION_REHEARSAL") != "1" or os.name != "nt",
    reason="set ADOPTION_REHEARSAL=1 on Windows to rehearse the adoption with real Terraform",
)

PASSPHRASE = "synthetic rehearsal passphrase"
ADDRESSES = [
    "oci_core_default_route_table.this",
    "oci_core_default_security_list.this[0]",
    "oci_core_instance.api",
    "oci_core_internet_gateway.this",
    "oci_core_subnet.public",
    "oci_core_vcn.this",
]
IMPORT_IDS = {
    "REPLACE_VCN_OCID": fake_oci.VCN,
    "REPLACE_INTERNET_GATEWAY_OCID": fake_oci.IGW,
    "REPLACE_DEFAULT_ROUTE_TABLE_OCID": fake_oci.ROUTES,
    "REPLACE_SECURITY_LIST_OCID": fake_oci.SECURITY,
    "REPLACE_SUBNET_OCID": fake_oci.SUBNET,
    "REPLACE_INSTANCE_OCID": fake_oci.INSTANCE,
}


def record(name: str, value: Any) -> None:
    target = os.environ.get("REHEARSAL_REPORT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"measure": name, "value": value}) + "\n")


# --- stand-in launchers --------------------------------------------------------

TERRAFORM_LAUNCHER = r'''
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path
lab = json.loads(Path(os.environ["REHEARSAL_LAB"]).read_text())
env = dict(os.environ) | lab["terraform_env"]
args = sys.argv[1:]
command = next((a for a in args if not a.startswith("-")), "")
hook = os.environ.get("REHEARSAL_HOOK", "")
def mark(name):
    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(lab["api"] + "/20160918/marker-" + name).read()
def hang():
    Path(lab["hanging"]).write_text("x")
    time.sleep(900)
if command == "apply":
    if hook == "hang-before-apply":
        hang()
    if hook == "wrong-password-at-apply":
        env["OCI_private_key_password"] = "not the passphrase"
    mark("apply-start")
code = subprocess.call([lab["terraform"], *args], env=env)
if command == "apply":
    mark("apply-end")
    if hook == "hang-after-apply":
        hang()
sys.exit(code)
'''

OCI_LAUNCHER = r'''
import json, os, re, subprocess, sys, urllib.error, urllib.request
from pathlib import Path
lab = json.loads(Path(os.environ["REHEARSAL_LAB"]).read_text())
args, flags = [], {}
raw = sys.argv[1:]
index = 0
while index < len(raw):
    if raw[index].startswith("--"):
        value = raw[index + 1] if index + 1 < len(raw) and not raw[index + 1].startswith("--") else True
        flags[raw[index][2:]] = value
        index += 1 if value is True else 2
    else:
        args.append(raw[index])
        index += 1
# Like the CLI, the key must open with the passphrase before any call.
opened = subprocess.run([lab["openssl"], "pkey", "-in", lab["key"], "-passin", "env:OCI_CLI_PASSPHRASE", "-noout"],
                        capture_output=True)
if opened.returncode != 0:
    sys.exit("The provided key is not a private key, or the provided passphrase is incorrect.")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def get(path):
    try:
        return json.load(opener.open(lab["api"] + "/20160918/" + path))
    except urllib.error.HTTPError as error:
        sys.exit("ServiceError " + str(error.code))
OPAQUE = ("definedTags", "freeformTags", "systemTags", "metadata", "extendedMetadata", "securityAttributes")
def kebab(key):
    key = key.replace("GBs", "Gbs").replace("GB", "Gb")
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"-\1", key).lower()
def cli(value):
    if isinstance(value, dict):
        return {kebab(k): (v if k in OPAQUE else cli(v)) for k, v in value.items()}
    return [cli(v) for v in value] if isinstance(value, list) else value
keys = get("list-keys")
def many(prefix):
    return [get(k) for k in keys if k.startswith(prefix)]
words = " ".join(args)
singles = {"network vcn get": ("vcns", "vcn-id"), "network internet-gateway get": ("internetGateways", "ig-id"),
           "network route-table get": ("routeTables", "rt-id"), "network security-list get": ("securityLists", "security-list-id"),
           "network subnet get": ("subnets", "subnet-id"), "compute instance get": ("instances", "instance-id"),
           "bv boot-volume get": ("bootVolumes", "boot-volume-id")}
lists = {"network vcn list": "vcns/", "compute instance list": "instances/", "network subnet list": "subnets/",
         "network route-table list": "routeTables/", "network security-list list": "securityLists/",
         "network internet-gateway list": "internetGateways/", "compute instance list-vnics": "vnics/"}
empty = ("bv boot-volume-backup list", "iam compartment list", "search resource structured-search",
         "network nat-gateway list", "network service-gateway list", "network local-peering-gateway list",
         "network drg-attachment list", "network nsg list")
if words == "iam region list":
    data = [{"key": "IAD", "name": "us-ashburn-1"}]
elif words in singles:
    kind, flag = singles[words]
    data = get(kind + "/" + flags[flag])
elif words in lists:
    data = many(lists[words])
elif words == "compute boot-volume-attachment list":
    data = get("bootVolumeAttachments")
elif words == "network private-ip list":
    data = [{"ipAddress": v["privateIp"]} for v in many("vnics/")]
elif words in empty:
    data = []
else:
    sys.exit("the stand-in does not know: " + words)
if data != []:
    print(json.dumps({"data": cli(data)}, indent=2))
'''

HARNESS = """
function global:Read-Host {{
    param($Prompt, [switch]$AsSecureString)
    if ($AsSecureString) {{ return (ConvertTo-SecureString $env:HARNESS_SECRET -AsPlainText -Force) }}
    $env:HARNESS_CONFIRM
}}
Set-Location '{cwd}'
{body}
exit $LASTEXITCODE
"""


# --- the lab -------------------------------------------------------------------


class Blackhole:
    """A proxy that records every request and refuses it."""

    def __init__(self) -> None:
        self.seen: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                return None

            def refuse(self) -> None:
                outer.seen.append(f"{self.command} {self.path}")
                self.send_error(403)

            do_GET = do_PUT = do_POST = do_DELETE = do_CONNECT = do_HEAD = refuse

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture(scope="module")
def tools(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    terraform = shutil.which("terraform")
    git = shutil.which("git")
    openssl = next((str(p / "mingw64" / "bin" / "openssl.exe") for p in Path(git or "").parents
                    if (p / "mingw64" / "bin" / "openssl.exe").is_file()), None)
    if not (terraform and openssl and PROVIDERS.is_dir()):
        pytest.skip("needs terraform, openssl and an initialized envs/production")
    mirror = tmp_path_factory.mktemp("providers") / "mirror"
    shutil.copytree(PROVIDERS, mirror)  # a copy: the original is never linked to
    return {"terraform": terraform, "openssl": openssl, "mirror": str(mirror), "user": os.environ["USERNAME"]}


class Lab:
    def __init__(self, root: Path, tools: dict[str, str]) -> None:
        self.root, self.tools = root, tools
        self.home = root / "home"
        self.store = self.home / ".docstore"
        self.production_store = self.store / "terraform" / "production"
        self.tf = root / "production"
        self.bin = root / "bin"
        for folder in (self.home / ".oci", self.production_store / "backups", self.tf, self.bin, root / "appdata"):
            folder.mkdir(parents=True)
        self.plan = self.production_store / "adopt.tfplan"
        self.state = self.production_store / "production.tfstate"
        self.backups = self.production_store / "backups"
        self.hanging = root / "hanging"
        self.requests_at_revocation: int | None = None
        self.revoke_after_apply = False
        self.unauthorized = False
        self.proxy = Blackhole()
        self._start_api()
        self._make_key_and_configs()
        self._copy_configuration()
        self._make_launchers()
        self.init()

    # -- fake API ---------------------------------------------------------------

    def _start_api(self) -> None:
        objects = fake_oci.api_objects(default_security_list=True)
        objects["regions"] = [{"key": "IAD", "name": "us-ashburn-1"}]
        self.api = fake_oci.FakeOci(objects)
        lab, original = self, self.api.server.RequestHandlerClass

        class Handler(original):  # type: ignore[valid-type, misc]
            def answer(self) -> None:
                path = self.path.split("?")[0].strip("/").removeprefix("20160918/")
                if path.startswith("marker-") or path == "list-keys":
                    if path == "marker-apply-end" and lab.revoke_after_apply:
                        lab.unauthorized = True
                    if path.startswith("marker-"):
                        lab.api.requests.append((self.command, path))
                    self.reply(200, list(lab.api.objects) if path == "list-keys" else {})
                elif lab.unauthorized:
                    lab.api.requests.append((self.command, path))
                    self.reply(401, {"code": "NotAuthenticated", "message": "revoked"})
                else:
                    original.answer(self)  # type: ignore[attr-defined]

            def reply(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("opc-request-id", "synthetic")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = do_POST = do_DELETE = answer

        self.api.server.RequestHandlerClass = Handler

    @property
    def objects(self) -> dict[str, Any]:
        return self.api.objects

    # -- files -----------------------------------------------------------------

    def _make_key_and_configs(self) -> None:
        self.key = self.home / ".oci" / "synthetic.pem"
        subprocess.run([self.tools["openssl"], "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-aes-256-cbc", "-pass", f"pass:{PASSPHRASE}", "-out", str(self.key)],
                       check=True, capture_output=True)
        (self.home / ".oci" / "config").write_text(
            "[DEFAULT]\nuser=ocid1.user.oc1..synthetic\nfingerprint=" + ":".join(["00"] * 16)
            + f"\ntenancy={fake_oci.COMPARTMENT}\nregion=us-ashburn-1\nkey_file={self.key}\n", encoding="ascii")
        dummy_ssh = self.root / "unused-ssh-key"
        dummy_ssh.write_text("unused\n")
        self.config = self.store / "adoption.json"
        self.config.write_text(json.dumps({
            "store_dir": str(self.store), "ssh_key": str(dummy_ssh), "ssh_user": "ubuntu",
            "remote_app_dir": "/home/ubuntu/sandbox", "container_name": "api", "certificate_name": "cert",
            "terraform_dir": str(self.tf), "oci_config_file": str(self.home / ".oci" / "config")}), encoding="utf-8")

    def _copy_configuration(self) -> None:
        # The production configuration, byte for byte. Never its tfvars or imports.
        for name in ("main.tf", "outputs.tf", "providers.tf", "variables.tf", "versions.tf", ".terraform.lock.hcl"):
            shutil.copy(PRODUCTION / name, self.tf / name)
        values = {
            "region": "us-ashburn-1", "oci_config_profile": "DEFAULT", "oci_auth": "APIKey",
            "compartment_ocid": fake_oci.COMPARTMENT, "availability_domain": fake_oci.AD,
            "fault_domain": "FAULT-DOMAIN-1", "source_image_ocid": fake_oci.IMAGE,
            "expected_public_ip": fake_oci.PUBLIC_IP, "expected_private_ip": fake_oci.PRIVATE_IP,
            "security_list_is_vcn_default": True, "network_ownership_confirmed": True}
        (self.tf / "terraform.tfvars").write_text(
            "".join(f"{k} = {json.dumps(v)}\n" for k, v in values.items()), encoding="utf-8")
        self.write_imports(IMPORT_IDS)

    def write_imports(self, ids: dict[str, str]) -> None:
        text = (PRODUCTION / "imports.tf.example").read_text(encoding="utf-8")
        for placeholder, identifier in ids.items():
            text = text.replace(placeholder, identifier)
        (self.tf / "imports.tf").write_text(text, encoding="utf-8")

    def _make_launchers(self) -> None:
        for name, source in (("terraform", TERRAFORM_LAUNCHER), ("oci", OCI_LAUNCHER)):
            script = self.root / f"{name}_launcher.py"
            script.write_text(source, encoding="utf-8")
            (self.bin / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        rc = self.root / "terraform.rc"
        rc.write_text("disable_checkpoint = true\n")
        hosts = {
            "oci_core.ComputeClient": self.api.url, "oci_core.VirtualNetworkClient": self.api.url,
            "oci_core.BlockstorageClient": self.api.url, "oci_identity.IdentityClient": self.api.url}
        self.terraform_env = {
            "TF_HOME_OVERRIDE": str(self.home), "TF_CLI_CONFIG_FILE": str(rc), "CHECKPOINT_DISABLE": "1",
            "CLIENT_HOST_OVERRIDES": ";".join(f"{k}={v}" for k, v in hosts.items()),
            "HTTP_PROXY": self.proxy.url, "HTTPS_PROXY": self.proxy.url, "NO_PROXY": "127.0.0.1,localhost"}
        self.lab_file = self.root / "lab.json"
        self.lab_file.write_text(json.dumps({
            "terraform": self.tools["terraform"], "openssl": self.tools["openssl"], "key": str(self.key),
            "api": self.api.url, "hanging": str(self.hanging), "terraform_env": self.terraform_env}), encoding="utf-8")

    # -- processes ----------------------------------------------------------------

    def environment(self, **extra: str) -> dict[str, str]:
        system = os.environ["SystemRoot"]
        env = {k: os.environ[k] for k in ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "TEMP", "TMP",
                                          "ProgramData", "ProgramFiles", "NUMBER_OF_PROCESSORS",
                                          "PROCESSOR_ARCHITECTURE") if k in os.environ}
        env["PATH"] = os.pathsep.join([str(self.bin), str(Path(sys.executable).parent), rf"{system}\System32", system,
                                       rf"{system}\System32\WindowsPowerShell\v1.0"])
        env.update(PSModuleAnalysisCachePath=str(self.root / "module-cache"), USERPROFILE=str(self.home), HOME=str(self.home), APPDATA=str(self.root / "appdata"),
                   LOCALAPPDATA=str(self.root / "appdata"), USERNAME=self.tools["user"], REHEARSAL_LAB=str(self.lab_file),
                   HTTP_PROXY=self.proxy.url, HTTPS_PROXY=self.proxy.url, NO_PROXY="127.0.0.1,localhost")
        env.update(extra)
        for name in ("terraform", "oci"):
            found = shutil.which(name, path=env["PATH"])
            assert found and Path(found).parent == self.bin, f"{name} must be the stand-in"
        return env

    def terraform(self, *args: str, directory: Path | None = None, password: str | None = PASSPHRASE,
                  check: bool = True) -> subprocess.CompletedProcess[str]:
        """The real Terraform, isolated, outside the adoption scripts."""
        env = self.environment() | self.terraform_env
        if password is not None:
            env.update(OCI_private_key_password=password, OCI_private_key_path=str(self.key))
        done = subprocess.run([self.tools["terraform"], f"-chdir={directory or self.tf}", *args], env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if check:
            assert done.returncode == 0, done.stdout + done.stderr
        return done

    def init(self, state: Path | None = None) -> None:
        self.terraform("init", "-input=false", "-no-color", "-reconfigure", f"-plugin-dir={self.tools['mirror']}",
                       f"-backend-config=path={(state or self.state).as_posix()}")

    def powershell(self, body: str, *, secret: str = PASSPHRASE, confirm: str = "IMPORT 6", hook: str = "",
                   wait: bool = True) -> Any:
        script = self.root / "harness.ps1"
        script.write_text(HARNESS.format(cwd=self.tf, body=body), encoding="utf-8")
        command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        env = self.environment(HARNESS_SECRET=secret, HARNESS_CONFIRM=confirm, REHEARSAL_HOOK=hook)
        executable = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
        command[0] = executable
        if not wait:
            log = open(self.root / "background.log", "w")
            return subprocess.Popen(command, cwd=self.root, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        done = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True, errors="replace", timeout=900,
                              stdin=subprocess.DEVNULL)
        done.stdout = done.stdout + done.stderr
        return done

    def script(self, name: str, arguments: str = "", **options: Any) -> Any:
        return self.powershell(f"& '{SCRIPTS / name}' -Config '{self.config}' {arguments}", **options)

    def preview(self, **options: Any) -> Any:
        return self.script("preview-adoption.ps1", **options)

    def check_oci(self, **options: Any) -> Any:
        return self.script("check-oci.ps1", **options)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.plan.read_bytes()).hexdigest()

    def apply(self, *, sha: str | None = None, extra: str = "", **options: Any) -> Any:
        return self.script("apply-adoption.ps1", f"-ReviewedSha256 {sha or self.sha256} {extra}", **options)

    def checks(self, *args: str) -> subprocess.CompletedProcess[str]:
        done = subprocess.run([sys.executable, "-I", str(SCRIPTS / "adoption_checks.py"), "--config", str(self.config), *args],
                              env=self.environment(), capture_output=True, text=True, errors="replace", timeout=600)
        done.stdout = done.stdout + done.stderr
        return done

    def undo(self) -> None:
        """The commands in the runbook, as written."""
        section = RUNBOOK.read_text(encoding="utf-8").split("### Undoing the import")[1]
        block = re.search(r"```powershell\n(.*?)```", section, re.S)
        assert block
        done = self.powershell(block[1] + "\n$global:LASTEXITCODE = 0")
        assert done.returncode == 0, done.stdout

    def finish_by_hand(self) -> Any:
        """The commands in the runbook, as written."""
        section = RUNBOOK.read_text(encoding="utf-8").split("### Finishing by hand")[1]
        block = re.search(r"```powershell\n(.*?)```", section, re.S)
        assert block
        return self.powershell(f"Set-Location '{ROOT}'\n$s = '{SCRIPTS}'\n" + block[1])

    def prepare(self) -> None:
        done = self.preview()
        assert done.returncode == 0 and "checker exit code: 0" in done.stdout, done.stdout
        done = self.check_oci()
        assert done.returncode == 0, done.stdout

    # -- observations ----------------------------------------------------------------

    def state_addresses(self) -> list[str]:
        done = self.terraform("state", "list", password=None, check=False)
        return sorted(done.stdout.split()) if done.returncode == 0 else []

    def apply_requests(self) -> list[tuple[str, str]]:
        marks = [path for _method, path in self.api.requests]
        start, end = marks.index("marker-apply-start"), marks.index("marker-apply-end")
        return self.api.requests[start + 1 : end]

    def nothing_imported(self) -> None:
        assert not self.state.exists(), "a state file was written"
        assert (self.tf / "imports.tf").exists()

    def assert_isolated(self) -> None:
        assert self.proxy.seen == [], f"a request tried to leave the machine: {self.proxy.seen}"
        assert {method for method, _path in self.api.requests} <= {"GET"}, "a write reached the API"

    def full_adoption(self) -> Any:
        self.prepare()
        done = self.apply()
        assert done.returncode == 0 and "IMPORT VERIFIED" in done.stdout, done.stdout
        return done

    def close(self) -> None:
        self.api.close()
        self.proxy.server.shutdown()


@pytest.fixture
def lab(tmp_path: Path, tools: dict[str, str]) -> Iterator[Lab]:
    built = Lab(tmp_path, tools)
    yield built
    built.assert_isolated()
    built.close()


def recovers(lab: Lab) -> None:
    """Undo per the runbook, then adopt again from a new preview."""
    lab.undo()
    assert not lab.state.exists() and (lab.tf / "imports.tf").exists() and not lab.plan.exists()
    lab.unauthorized = lab.revoke_after_apply = False
    lab.api.requests.clear()
    lab.full_adoption()
    assert lab.state_addresses() == ADDRESSES


# --- isolation -------------------------------------------------------------------


def test_the_proxy_catches_a_request_that_is_not_redirected(lab: Lab):
    """Positive control, with a name that cannot resolve to anything real."""
    lab.terraform_env["CLIENT_HOST_OVERRIDES"] = "oci_identity.IdentityClient=https://rehearsal.invalid"
    work = lab.root / "control"
    work.mkdir()
    (work / "main.tf").write_text(
        'terraform {\n  required_providers {\n    oci = { source = "oracle/oci" }\n  }\n}\n'
        'provider "oci" {\n  region = "us-ashburn-1"\n  config_file_profile = "DEFAULT"\n  auth = "APIKey"\n}\n'
        'data "oci_identity_regions" "check" {}\n', encoding="ascii")
    lab.terraform("init", "-input=false", "-no-color", f"-plugin-dir={lab.tools['mirror']}", directory=work)
    done = lab.terraform("plan", "-input=false", "-no-color", directory=work, check=False)
    assert done.returncode != 0
    assert lab.proxy.seen and all("rehearsal.invalid" in entry for entry in lab.proxy.seen), lab.proxy.seen
    record("positive control: proxy recorded the unredirected request", len(lab.proxy.seen))
    lab.proxy.seen.clear()


def test_the_provider_cannot_fall_back_to_another_key(lab: Lab):
    done = lab.terraform("plan", "-input=false", "-no-color", password="wrong", check=False)
    assert done.returncode != 0 and "private key" in done.stdout + done.stderr
    assert lab.api.requests == []


# --- the whole procedure ---------------------------------------------------------


def test_full_adoption_with_the_committed_scripts(lab: Lab):
    done = lab.preview()
    assert done.returncode == 0, done.stdout
    assert "Plan: 6 to import, 0 to add, 0 to change, 0 to destroy." in done.stdout
    assert "checker exit code: 0" in done.stdout
    assert not lab.state.exists(), "a preview wrote state"
    sha = lab.sha256

    done = lab.check_oci()
    assert done.returncode == 0 and "Terraform authentication: PASSED" in done.stdout, done.stdout
    done = lab.checks("review")
    assert done.returncode == 0, done.stdout
    done = lab.checks("preflight", "--reviewed-sha256", sha)
    assert done.returncode == 0, done.stdout
    record("preflight checks passed", done.stdout.count("ok    "))

    done = lab.apply(extra="-CheckOnly")
    assert done.returncode == 0 and "all gates passed" in done.stdout, done.stdout
    lab.nothing_imported()

    lab.api.requests.clear()
    started = time.time()
    done = lab.apply()
    assert done.returncode == 0 and "IMPORT VERIFIED" in done.stdout, done.stdout
    record("apply script duration, seconds", round(time.time() - started))
    assert "Apply complete! Resources: 6 imported, 0 added, 0 changed, 0 destroyed." in done.stdout
    during = lab.apply_requests()
    record("API requests made by terraform apply", len(during))
    assert during == [], "apply of a saved import plan was expected not to read again"

    assert lab.state_addresses() == ADDRESSES
    assert not (lab.tf / "imports.tf").exists() and (lab.production_store / "imports.tf.applied").exists()
    assert not lab.plan.exists() and not (lab.production_store / "verify.tfplan").exists()
    assert hashlib.sha256(next(lab.backups.glob("adopt-applied-*.tfplan")).read_bytes()).hexdigest() == sha

    # State backup integrity: equal to the state, and usable to rebuild it.
    (backup,) = lab.backups.glob("production-*.tfstate")
    saved, current = json.loads(backup.read_bytes()), json.loads(lab.terraform("state", "pull", password=None).stdout)
    assert (saved["lineage"], saved["serial"], saved["resources"], saved["outputs"]) == (
        current["lineage"], current["serial"], current["resources"], current["outputs"])
    assert len(saved["resources"]) == 6 and sorted(saved["outputs"]) == [
        "instance_id", "private_ip", "public_ip", "subnet_id", "vcn_id"]
    record("state backup: resources, serial", [len(saved["resources"]), saved["serial"]])

    # A fresh plan without the import blocks reports no changes.
    done = lab.terraform("plan", "-input=false", "-no-color", "-detailed-exitcode", check=False)
    assert done.returncode == 0 and "No changes." in done.stdout, done.stdout + done.stderr
    record("fresh plan after import, -detailed-exitcode", done.returncode)

    lab.state.unlink()
    lab.terraform("state", "push", str(backup), password=None)
    assert lab.state_addresses() == ADDRESSES
    done = lab.terraform("plan", "-input=false", "-no-color", "-detailed-exitcode", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    record("state rebuilt from the backup, plan exit code", done.returncode)

    everything = [p for p in lab.root.rglob("*") if p.is_file() and p.suffix in {".log", ".tfstate", ".json", ".txt"}]
    assert all(PASSPHRASE not in p.read_text(errors="ignore") for p in everything)

    done = lab.apply(sha=sha)
    assert done.returncode != 0, "a second run must be refused"


# --- gates: hash, age, backend, freshness ---------------------------------------


def test_wrong_hash_expired_plan_wrong_backend_and_stale_inventory(lab: Lab):
    lab.prepare()

    done = lab.apply(sha="0" * 64)
    assert done.returncode != 0 and "FAIL  plan SHA-256" in done.stdout, done.stdout
    lab.nothing_imported()

    done = lab.apply(extra="-MaxPlanAgeHours 0")
    assert done.returncode != 0 and "FAIL  plan age" in done.stdout, done.stdout
    lab.nothing_imported()

    lab.init(state=lab.root / "elsewhere" / "other.tfstate")
    done = lab.apply()
    assert done.returncode != 0 and "FAIL  the initialized backend writes to the configured state file" in done.stdout
    assert not (lab.root / "elsewhere" / "other.tfstate").exists()
    lab.nothing_imported()
    lab.init()

    old = time.time() - 45 * 60
    for path in (lab.store / "inventory").glob("*.json"):
        os.utime(path, (old, old))
    done = lab.apply()
    assert done.returncode != 0 and "FAIL  inventory age" in done.stdout, done.stdout
    lab.nothing_imported()
    assert "marker-apply-start" not in [p for _m, p in lab.api.requests]


# --- drift -------------------------------------------------------------------------


def open_port_8000(lab: Lab) -> None:
    lab.objects[f"securityLists/{fake_oci.SECURITY}"]["ingressSecurityRules"].append(fake_oci.tcp(8000))


def add_a_tag(lab: Lab) -> None:
    lab.objects[f"vcns/{fake_oci.VCN}"]["freeformTags"] = {"set-by-hand": "changed"}


def add_a_subnet(lab: Lab) -> None:
    other = dict(lab.objects[f"subnets/{fake_oci.SUBNET}"], id="ocid1.subnet.oc1.iad.added")
    lab.objects["subnets/ocid1.subnet.oc1.iad.added"] = other


@pytest.mark.parametrize("drift", [open_port_8000, add_a_tag, add_a_subnet])
def test_drift_before_the_inventory_stops_the_import(lab: Lab, drift: Any):
    done = lab.preview()
    assert done.returncode == 0, done.stdout
    drift(lab)
    done = lab.check_oci()
    assert done.returncode == 0, done.stdout
    done = lab.apply()
    assert done.returncode != 0 and "Preflight failed" in done.stdout, done.stdout
    record(f"drift before inventory ({drift.__name__})", re.findall(r"FAIL  (.*)", done.stdout)[:2])
    lab.nothing_imported()


@pytest.mark.parametrize("drift", [open_port_8000, add_a_tag])
def test_drift_after_the_inventory_is_caught_only_by_the_verification_plan(lab: Lab, drift: Any):
    lab.prepare()
    original = json.loads(json.dumps(lab.objects))
    drift(lab)
    done = lab.apply()
    assert done.returncode != 0 and "IMPORT VERIFIED" not in done.stdout, done.stdout
    assert "Apply complete! Resources: 6 imported" in done.stdout, "the preflight cannot see this"
    assert "Strict check returned 1" in done.stdout and "Do NOT apply verify.tfplan" in done.stdout, done.stdout
    assert lab.state_addresses() == ADDRESSES and list(lab.backups.glob("production-*.tfstate"))
    verify = lab.production_store / "verify.tfplan"
    shown = json.loads(lab.terraform("show", "-json", str(verify), password=None).stdout)
    changes = {c["address"]: c["change"]["actions"] for c in shown["resource_changes"] if c["change"]["actions"] != ["no-op"]}
    record(f"drift after inventory ({drift.__name__}): verification plan proposes", changes or "drift only")
    lab.assert_isolated()

    lab.objects.clear()
    lab.objects.update(original)  # the owner reverts the change by hand
    recovers(lab)


# --- incorrect identities -------------------------------------------------------


@pytest.mark.parametrize(
    ("placeholder", "identifier"),
    [("REPLACE_VCN_OCID", "ocid1.vcn.oc1.iad.nothing"), ("REPLACE_INSTANCE_OCID", "ocid1.instance.oc1.iad.nothing")],
)
def test_a_nonexistent_identity_gives_no_acceptable_plan(lab: Lab, placeholder: str, identifier: str):
    lab.write_imports(IMPORT_IDS | {placeholder: identifier})
    done = lab.preview()
    assert done.returncode != 0, done.stdout
    record(f"preview with a nonexistent {placeholder}: plan file left behind", lab.plan.exists())
    assert not lab.plan.exists()
    lab.nothing_imported()


def test_another_existing_resource_is_rejected(lab: Lab):
    other = "ocid1.securitylist.oc1.iad.unrelated"
    lab.objects[f"securityLists/{other}"] = dict(
        lab.objects[f"securityLists/{fake_oci.SECURITY}"], id=other, ingressSecurityRules=[fake_oci.tcp(22)])
    lab.write_imports(IMPORT_IDS | {"REPLACE_SECURITY_LIST_OCID": other})
    done = lab.preview()
    assert done.returncode != 0, done.stdout
    assert "checker exit code: 0" not in done.stdout
    record("preview with another security list", re.findall(r"(?m)^(Error: .*|Plan: .*|REJECTED.*)$", done.stdout)[:3])
    lab.nothing_imported()


def test_identities_changed_after_the_review_are_refused(lab: Lab):
    lab.prepare()
    lab.write_imports(IMPORT_IDS | {"REPLACE_SUBNET_OCID": "ocid1.subnet.oc1.iad.edited"})
    done = lab.apply()
    assert done.returncode != 0 and "FAIL  configuration on disk equals" in done.stdout, done.stdout
    lab.nothing_imported()


def test_state_verification_rejects_other_identities_in_real_state(lab: Lab):
    lab.full_adoption()
    applied = lab.production_store / "imports.tf.applied"
    applied.write_text(applied.read_text().replace(fake_oci.SUBNET, "ocid1.subnet.oc1.iad.other"))
    done = lab.checks("state", "--plan", str(next(lab.backups.glob("adopt-applied-*.tfplan"))))
    assert done.returncode == 1 and "FAIL  oci_core_subnet.public" in done.stdout, done.stdout


# --- authentication ----------------------------------------------------------------


def test_wrong_passphrase_at_each_step(lab: Lab):
    done = lab.preview(secret="mistyped")
    assert done.returncode != 0, done.stdout
    record("preview with a wrong passphrase: plan file left behind", lab.plan.exists())
    lab.nothing_imported()
    assert not lab.plan.exists(), "a failed preview must not leave a plan that blocks the next one"

    lab.prepare()
    done = lab.check_oci(secret="mistyped")
    assert done.returncode != 0 and "could not authenticate" in done.stdout, done.stdout
    # Its old results were removed first, so nothing stale can be reused.
    done = lab.apply()
    assert done.returncode != 0, done.stdout
    lab.nothing_imported()
    assert lab.check_oci().returncode == 0

    done = lab.apply(secret="mistyped")
    assert done.returncode != 0 and "authentication failed" in done.stdout, done.stdout
    lab.nothing_imported()
    assert "marker-apply-start" not in [p for _m, p in lab.api.requests]


def test_what_a_wrong_passphrase_would_do_to_terraform_apply_itself(lab: Lab):
    """Measures why the script checks the passphrase first."""
    lab.prepare()
    done = lab.terraform("apply", "-input=false", "-no-color", str(lab.plan), password="wrong", check=False)
    record("direct apply with a wrong passphrase: exit code", done.returncode)
    record("direct apply with a wrong passphrase: state written", lab.state.exists())
    record("direct apply with a wrong passphrase: resources in state", len(lab.state_addresses()))
    assert done.returncode != 0


def test_authentication_lost_after_the_apply_leaves_the_state_intact(lab: Lab):
    lab.prepare()
    lab.revoke_after_apply = True
    done = lab.apply()
    assert done.returncode != 0 and "The verification plan failed" in done.stdout, done.stdout
    assert lab.state_addresses() == ADDRESSES and list(lab.backups.glob("production-*.tfstate"))
    # Once access is back, the runbook's block finishes it: nothing is undone.
    lab.unauthorized = lab.revoke_after_apply = False
    done = lab.finish_by_hand()
    assert done.returncode == 0 and "IMPORT VERIFIED BY HAND" in done.stdout, done.stdout
    assert lab.state_addresses() == ADDRESSES and not (lab.tf / "imports.tf").exists()
    record("authentication lost after apply: finished by hand", True)


# --- failed and interrupted imports ---------------------------------------------


def test_a_failed_apply_stops_and_can_be_undone(lab: Lab):
    lab.prepare()
    done = lab.apply(hook="wrong-password-at-apply")
    assert done.returncode != 0 and "terraform apply failed" in done.stdout, done.stdout
    assert "IMPORT VERIFIED" not in done.stdout and (lab.tf / "imports.tf").exists() and lab.plan.exists()
    record("failed apply: state written", lab.state.exists())
    record("failed apply: resources in state", len(lab.state_addresses()))
    record("failed apply: state backup made", len(list(lab.backups.glob("production-*.tfstate"))))
    if lab.state.exists():
        assert list(lab.backups.glob("production-*.tfstate"))
        done = lab.apply()
        assert done.returncode != 0 and "FAIL  no state file yet" in done.stdout, done.stdout
    recovers(lab)


def interrupt(lab: Lab, hook: str) -> None:
    lab.prepare()
    process = lab.apply(hook=hook, wait=False)
    deadline = time.time() + 300
    while not lab.hanging.exists():
        assert process.poll() is None and time.time() < deadline, (lab.root / "background.log").read_text()
        time.sleep(0.5)
    # The window is closed: the whole process tree ends at once.
    subprocess.run([rf"{os.environ['SystemRoot']}\System32\taskkill.exe", "/T", "/F", "/PID", str(process.pid)],
                   check=True, capture_output=True)
    process.wait(timeout=60)
    lab.hanging.unlink()


def test_interrupted_before_terraform_applied(lab: Lab):
    interrupt(lab, "hang-before-apply")
    lab.nothing_imported()
    assert lab.plan.exists()
    done = lab.apply()
    assert done.returncode == 0 and "IMPORT VERIFIED" in done.stdout, done.stdout
    record("interrupted before apply: same plan could simply be run again", True)


def test_interrupted_after_terraform_applied(lab: Lab):
    interrupt(lab, "hang-after-apply")
    assert lab.state_addresses() == ADDRESSES
    record("interrupted after apply: state backup made by the script", len(list(lab.backups.glob("production-*.tfstate"))))
    assert (lab.tf / "imports.tf").exists() and lab.plan.exists()
    done = lab.apply()
    assert done.returncode != 0 and "FAIL  no state file yet" in done.stdout, done.stdout
    recovers(lab)


# --- state backup failure -------------------------------------------------------


def test_a_state_backup_that_fails_stops_everything_after_it(lab: Lab):
    lab.prepare()
    icacls = rf"{os.environ['SystemRoot']}\System32\icacls.exe"
    user = lab.tools["user"]
    subprocess.run([icacls, str(lab.backups), "/deny", f"{user}:(WD,AD)"], check=True, capture_output=True)
    try:
        done = lab.apply()
    finally:
        subprocess.run([icacls, str(lab.backups), "/remove:d", user], check=True, capture_output=True)
    assert done.returncode != 0 and "State backup failed" in done.stdout, done.stdout
    assert "State verification" not in done.stdout and (lab.tf / "imports.tf").exists() and lab.plan.exists()
    assert lab.state_addresses() == ADDRESSES
    assert not list(lab.backups.glob("*.tfstate"))

    # Finishing by hand, as the runbook describes, once the folder is writable.
    done = lab.finish_by_hand()
    assert done.returncode == 0 and "IMPORT VERIFIED BY HAND" in done.stdout, done.stdout
    assert list(lab.backups.glob("by-hand-*.tfstate")) and list(lab.backups.glob("adopt-applied-*.tfplan"))
    assert not (lab.tf / "imports.tf").exists() and not lab.plan.exists()
    done = lab.terraform("plan", "-input=false", "-no-color", "-detailed-exitcode", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    record("state backup failure: finished with the runbook block, plan exit code", done.returncode)


# --- found by the rehearsal, or not covered above -------------------------------


def test_a_rejected_preview_gives_no_hash_and_blocks_nothing(lab: Lab):
    original = json.loads(json.dumps(lab.objects))
    open_port_8000(lab)
    done = lab.preview()
    assert done.returncode != 0 and "was rejected" in done.stdout, done.stdout
    assert "plan SHA-256" not in done.stdout and not lab.plan.exists()
    assert list(lab.production_store.glob("rejected-*.tfplan"))
    record("rejected preview: summary", re.findall(r"(?m)^Plan: .*$", done.stdout))
    lab.nothing_imported()
    lab.objects.clear()
    lab.objects.update(original)
    lab.full_adoption()


def test_a_plan_replaced_while_waiting_for_confirmation_is_refused(lab: Lab):
    lab.prepare()
    replace = (
        f"function global:Read-Host {{ param($Prompt, [switch]$AsSecureString)\n"
        f"  if ($AsSecureString) {{ return (ConvertTo-SecureString $env:HARNESS_SECRET -AsPlainText -Force) }}\n"
        f"  Add-Content -Path '{lab.plan}' -Value 'x'; 'IMPORT 6' }}\n"
    )
    done = lab.powershell(
        replace + f"& '{SCRIPTS / 'apply-adoption.ps1'}' -Config '{lab.config}' -ReviewedSha256 {lab.sha256}")
    assert done.returncode != 0 and "FAIL  plan SHA-256" in done.stdout, done.stdout
    lab.nothing_imported()
    assert "marker-apply-start" not in [p for _m, p in lab.api.requests]


@pytest.mark.parametrize("name", ["TF_HOME_OVERRIDE", "TF_REATTACH_PROVIDERS", "OCI_CLI_KEY_FILE", "TF_VAR_region"])
def test_an_override_variable_stops_the_import(lab: Lab, name: str):
    lab.prepare()
    done = lab.powershell(
        f"$env:{name} = 'x'\n& '{SCRIPTS / 'apply-adoption.ps1'}' -Config '{lab.config}' -ReviewedSha256 {lab.sha256}")
    assert done.returncode != 0 and name in done.stdout, done.stdout
    lab.nothing_imported()
