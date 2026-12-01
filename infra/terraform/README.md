# Terraform for the Document Storage Agent

Operating instructions. Design, inventory, costs and validation results are in
[docs/HW3-M2-TERRAFORM.md](../../docs/HW3-M2-TERRAFORM.md).

**Production's six existing network and compute resources were imported on
2026-12-01**, with nothing added, changed or destroyed
([record](../../docs/HW3-M2-TERRAFORM.md#production-adoption-phase-2c6)). The
adoption steps below are done; do not repeat them. A disposable environment was
provisioned the same day and must be destroyed by 2026-12-08
([runbook](../../docs/HW3-M2-DISPOSABLE-RUNBOOK.md)). Applying and destroying still
need explicit approval.

## Layout

| Path | Purpose |
| --- | --- |
| `envs/production/` | Adopts the existing deployment. It must never create anything |
| `envs/disposable/` | Builds an isolated, throwaway environment |
| `modules/network`, `modules/compute` | Used by disposable environments only |
| `bootstrap/` | cloud-init and host scripts |
| `scripts/check_plan.py` | Rejects any production plan that changes infrastructure |
| `scripts/check_disposable_plan.py` | Rejects a disposable plan that touches anything but its own resources |
| `scripts/disposable/` | Guarded provisioning, verification and teardown of a disposable environment ([runbook](../../docs/HW3-M2-DISPOSABLE-RUNBOOK.md)) |
| `scripts/adoption/` | Operator scripts for the production adoption ([runbook](../../docs/HW3-M2-ADOPTION-RUNBOOK.md)) |
| `scripts/render_cloud_init.sh` | Writes the cloud-init document for validation |

## Prerequisites

- Terraform 1.17.x. Download it from `releases.hashicorp.com`, verify the signed
  `SHA256SUMS`, then the archive's checksum.
- The OCI provider (`~> 9.15`, locked at 9.15.0) is fetched by `terraform init`.
- An OCI configuration profile that **you** own, in `~/.oci/config`: either an
  API key (`oci_auth = "APIKey"`) or a session token (`"SecurityToken"`).
  Creating one is an owner action in the OCI Console or CLI. These files create
  no key, user or policy.
- An encrypted location for state, outside the repository (for example a
  BitLocker or other encrypted volume).

## Passphrase-protected API keys

An encrypted API key works without its passphrase being stored in any file.
Supply it through the environment of one terminal session:

| Variable | Read by |
| --- | --- |
| `OCI_private_key_password` | Terraform provider |
| `OCI_private_key_path` | Terraform provider |
| `OCI_CLI_PASSPHRASE` | OCI CLI |

**Terraform needs both of its variables.** With `auth = "APIKey"`, the provider
(9.15.0) takes the user, tenancy and fingerprint from `~/.oci/config`, but that
file loader only uses a `pass_phrase` written in the file. A passphrase from the
environment is applied only when the key path also comes from the environment.

In Windows PowerShell, in your own terminal (it prompts for input):

```powershell
& {
  $secure = Read-Host 'OCI API key passphrase' -AsSecureString
  try {
    $env:OCI_private_key_password = [System.Net.NetworkCredential]::new('', $secure).Password
    $env:OCI_private_key_path = "$env:USERPROFILE\.oci\oci_api_key.pem"   # your key_file
    $env:OCI_CLI_PASSPHRASE = $env:OCI_private_key_password

    # terraform or oci commands go here

  } finally {
    Remove-Item Env:OCI_private_key_password, Env:OCI_private_key_path, Env:OCI_CLI_PASSPHRASE -ErrorAction SilentlyContinue
  }
}
```

- Never put the passphrase in a `.tf` or `tfvars` file, a provider block, a
  command argument, a shell profile or a persistent variable (`setx`).
- Keep `TF_LOG` and `TF_LOG_PROVIDER` unset: debug logs record request headers.
- Programs started from that session inherit the variables until they are
  removed.
- `can not create client, bad configuration: did not find a proper
  configuration for private key` means a variable is missing **or** the
  passphrase is wrong. The message is the same for both.
- To test authentication without planning production, run `terraform plan` in a
  separate folder that holds only an `oracle/oci` provider block like the one in
  `envs/production/providers.tf` (with literal values) and
  `data "oci_identity_regions" "check" {}`.

This was checked on Windows with PowerShell. Other shells need the same variable
names.

## Validate without any credential

```sh
terraform fmt -check -recursive infra/terraform
for env in production disposable; do
  terraform -chdir=infra/terraform/envs/$env init -backend=false -lockfile=readonly
  terraform -chdir=infra/terraform/envs/$env validate
  terraform -chdir=infra/terraform/envs/$env test          # mock provider
done
pytest tests/test_terraform_check_plan.py tests/test_terraform_infra.py
TERRAFORM_OFFLINE_PLAN=1 pytest tests/test_terraform_offline_plan.py   # real provider, fake API
```

While `envs/production/imports.tf` exists, `terraform test` fails there with
`Cannot import resources from mock providers`. Run it before creating the file,
or move the file aside for the test and put it back.

## State and secrets

- Local state, one file per environment, path chosen at `init`:
  `-backend-config="path=/encrypted/docstore/production.tfstate"`. Without it,
  state lands unencrypted in the environment's folder.
- State and plan files contain OCIDs, IP addresses and instance metadata. The
  `.gitignore` files exclude state, plans, `.terraform/`, real `tfvars`,
  `imports.tf`, `*.local.*` and keys. They match **names**: save a plan as
  `*.tfplan` or `*plan*.json`, never under another name, and check `git status`
  before committing.
- No application credential is a Terraform variable or part of cloud-init.
- Back up before every command that writes state, and after it:
  ```sh
  terraform state pull > /encrypted/docstore/backups/production-$(date +%Y%m%dT%H%M%S).tfstate
  ```
- One operator at a time. Local state locking only protects one machine.

## Production

### Resource ownership and import mapping

| Address | Import ID | Notes |
| --- | --- | --- |
| `oci_core_vcn.this` | VCN OCID | |
| `oci_core_internet_gateway.this` | Gateway OCID | |
| `oci_core_default_route_table.this` | Route table OCID | The VCN's default table |
| `oci_core_default_security_list.this[0]` | Security list OCID | If `security_list_is_vcn_default = true` |
| `oci_core_security_list.this[0]` | Security list OCID | Otherwise |
| `oci_core_subnet.public` | Subnet OCID | |
| `oci_core_instance.api` | Instance OCID | Includes the boot volume and primary VNIC |

Not managed: the compartment, availability domain and source image (inputs); the
boot volume as a resource of its own; the VNIC, private IP and ephemeral public
IP (checked, never declared); default DHCP options; IAM; anything on the host.

OCIDs belong in the ignored files `envs/production/inventory.local.md`,
`terraform.tfvars` and, during adoption, `imports.tf`.

### Adoption checklist

Before touching state:

- [ ] Owner approves the adoption window; no deployment or console change in it.
- [ ] In the console, find the tenancy OCID (the root compartment).
- [ ] Is the subnet's security list the VCN default? Set
      `security_list_is_vcn_default`.
- [ ] Is anything else using the VCN, gateway, route table, security list or
      subnet? Set `network_ownership_confirmed = true` only if not. If shared,
      stop: those resources must become data sources first.
- [ ] Note any description on the ingress and egress rules
      (`ingress_rule_descriptions`, `egress_rule_description`).
- [ ] With separate approval, take a manual boot volume backup.
- [ ] Copy `.env`, the Google token, `.htpasswd` and `/etc/letsencrypt` to an
      encrypted location.
- [ ] Copy `terraform.tfvars.example` to `terraform.tfvars` and fill it in.

Preview (reads OCI, writes no state):

```sh
cd infra/terraform/envs/production
terraform init -backend-config="path=/encrypted/docstore/production.tfstate"
cp imports.tf.example imports.tf       # fill in the OCIDs; one security list block
terraform plan -out=adopt.tfplan
terraform show -json adopt.tfplan | python ../../scripts/check_plan.py --allow-import -
```

With a passphrase-protected key on Windows, use the script instead, from the
repository root. It needs `~/.docstore/adoption.json`
([setup](../../docs/HW3-M2-ADOPTION-RUNBOOK.md#set-up-once-per-machine)), an
initialized `envs/production` and a filled-in `imports.tf`. It saves the plan and
its log outside the repository, runs the checker and prints the plan's SHA-256:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\infra\terraform\scripts\adoption\preview-adoption.ps1
```

- [ ] The plan reads exactly `6 to import, 0 to add, 0 to change, 0 to destroy`.
      The checker does not count imports, so read this line yourself.
- [ ] The checker says `ACCEPTED`.
- [ ] A second person reads the whole plan.

If anything differs, change the **configuration or variables**, never the cloud
resource, and plan again. Do not add `ignore_changes` to silence a difference
you cannot explain.

Import (writes state only; needs its own approval). Follow the
[adoption runbook](../../docs/HW3-M2-ADOPTION-RUNBOOK.md): it adds backups, a
reviewer, and checks against a stale plan that `terraform apply` does not make
on its own. The commands in outline:

```sh
terraform apply adopt.tfplan            # only this exact, reviewed plan
rm imports.tf adopt.tfplan
terraform plan -out=verify.tfplan
terraform show -json verify.tfplan | python ../../scripts/check_plan.py -
rm verify.tfplan
```

- [ ] The strict check says `ACCEPTED` (no import flag).
- [ ] State is backed up.
- [ ] Public checks behave as before (`/health` 200, protected URL 401, port
      8000 closed).

Alternative, one resource at a time, in the order of the table above:
`terraform import <address> <OCID>`. It writes state immediately, and plans made
part-way show creates. **Never apply while any resource is missing from state:**
"creating" a default route table or default security list overwrites the live
rules.

### Undoing an adoption

`terraform state rm <address>` (or deleting the state file) makes Terraform
forget a resource without touching it.

### Rules that stay in force

- Run the checker before any production apply. After adoption it should only
  ever say `ACCEPTED`; a real change needs a reviewed design change first.
- Never `terraform destroy` in production.
- Never remove a production `resource` block to "clean up": `prevent_destroy`
  does not apply once the block is gone, and destroying the default route table
  or security list clears their rules. Use `terraform state rm`.
- Never write `create_vnic_details` or `metadata` on the production instance.

### What the plan checker does

`check_plan.py` reads `terraform show -json` output and exits 0 only if every
declared production resource is present and unchanged. It exits 1 for any
create, update, delete, replace, forget, unknown action, drift, pending import
(unless `--allow-import`), failed check, missing or extra resource, and 2 for
output that is not a complete plan. It prints addresses and action names only.

It supplements review. It cannot tell that a plan was made with
`-refresh=false`, cannot see changes made after planning, and cannot judge
whether the declared configuration is the right one.

## Disposable environments

**Use `scripts/disposable/disposable.ps1`**, as described in the
[disposable runbook](../../docs/HW3-M2-DISPOSABLE-RUNBOOK.md). It adds capacity
checks, state and identity gates and verification. The commands below show what
Terraform does underneath and have none of those protections.

**Never point this environment at the production state file.** The plan would
propose destroying the production resources, and `prevent_destroy` would not stop
it. Run `scripts/check_disposable_plan.py` on every plan.

### Before creating one

- [ ] Explicit approval to create resources.
- [ ] **Limits, Quotas and Usage:** an E2.1.Micro is still available (the free
      allowance is two and production uses one), boot plus block storage stays
      within 200 GB, and the VCN limit is not reached.
- [ ] Cost reviewed. Any shape other than E2.1.Micro is billable and needs
      explicit approval. A public IP's cost is unconfirmed.
- [ ] A separate compartment if an administrator can provide one.
- [ ] A new SSH key pair, and separate test credentials (never production's).
- [ ] An x86_64 Ubuntu 24.04 image OCID for the region.

### Create

```sh
cd infra/terraform/envs/disposable
cp terraform.tfvars.example terraform.tfvars    # fill in; then cost_and_quota_reviewed = true
terraform init -backend-config="path=/encrypted/docstore/<environment>.tfstate"
terraform plan -out=create.tfplan               # review: creates only
terraform show -json create.tfplan | python ../../scripts/check_disposable_plan.py -
terraform apply create.tfplan                   # only if ACCEPTED and approved
```

### Finish the host (by hand)

1. `ssh ubuntu@<public-ip> 'cloud-init status --wait'`
2. Check `docker compose version` (5.7.1), `swapon --show`, `sudo iptables -S INPUT`.
3. TLS. For a rehearsal, a self-signed certificate:
   ```sh
   sudo mkdir -p /etc/letsencrypt/live/docstore-ip
   sudo openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=rehearsal \
     -addext subjectAltName=IP:<public-ip> \
     -keyout /etc/letsencrypt/live/docstore-ip/privkey.pem \
     -out /etc/letsencrypt/live/docstore-ip/fullchain.pem
   ```
   Verify it with `curl --cacert`, never `-k`. Issuing a trusted IP certificate
   is still not a validated, documented step.
4. `sudo htpasswd -c -B /etc/nginx/.htpasswd <name>`, then
   `sudo chown root:www-data /etc/nginx/.htpasswd && sudo chmod 0640 /etc/nginx/.htpasswd`
5. `~/sandbox/.env`, mode 600, with test or synthetic values and
   `CALENDAR_IMPL=fake`, `TRACKER_IMPL=fake`.
6. `sudo docstore-enable-gateway <public-ip>`. It installs the config copied to
   the host at provisioning; to install a release's own config, set
   `DOCSTORE_SHARE` to that checkout's `infra/nginx`.
7. Registry access: give the release script a **separate** read-only GHCR token
   on standard input when deploying. Do not store it on the host.
8. Deploy a published digest with the Milestone 2 tooling (see the main
   document). Until an image is published, only a
   [manual rehearsal](../../docs/HW3-M2-DISPOSABLE-RUNBOOK.md#deploying-the-application-by-hand)
   is possible. Either way the host needs Docker's classic image store first.

### Tear down

```sh
terraform plan -destroy -out=destroy.tfplan     # review: only this environment
terraform show -json destroy.tfplan | python ../../scripts/check_disposable_plan.py --destroy -
terraform apply destroy.tfplan                  # only if ACCEPTED
terraform state list                            # must be empty
```

- [ ] In the console, no instance, **boot volume**, volume backup, public IP or
      VCN with this `environment` tag or name remains.
- [ ] Test credentials, tokens and SSH keys revoked.
- [ ] State file deleted once the above is confirmed.
- [ ] Cost Analysis shows no unexpected charge a day later.
