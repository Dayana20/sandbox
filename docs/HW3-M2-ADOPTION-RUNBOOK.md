# Production adoption runbook (Phase 2C.6): safety review, backups, import

For the operator and the independent reviewer. Background is in
[HW3-M2-TERRAFORM.md](HW3-M2-TERRAFORM.md), general Terraform instructions in
[infra/terraform/README.md](../infra/terraform/README.md).

**The production import was done on 2026-12-01. Do not run it again.** The script
refuses while a state file exists. Results are in the
[adoption record](HW3-M2-TERRAFORM.md#production-adoption-phase-2c6), and what to
do now is in [After the import](#7-after-the-import). The import path was first
[rehearsed offline](HW3-M2-TERRAFORM.md#offline-adoption-rehearsal) with real
Terraform against a fake API. Sections 0 to 6 are the procedure as it was used,
kept for recovery and for any later adoption.

The import writes Terraform state for six existing resources and changes nothing
in OCI. The risks are a wrong state, and a later apply that acts on it.

## Where things are

The scripts are in
[`infra/terraform/scripts/adoption/`](../infra/terraform/scripts/adoption/).
The reviewer should read `apply-adoption.ps1` and `adoption_checks.py` too.
Their offline tests are in `tests/test_adoption_scripts.py`.

| Script | Does | Changes anything? |
| --- | --- | --- |
| `check-oci.ps1` | Collects a fresh OCI inventory with read-only calls | Local files |
| `preview-adoption.ps1` | Makes the preview plan | A plan file |
| `health-check.ps1` | Public `GET`/`HEAD` checks | Local files |
| `host-check.sh` (sends `host-state.sh` to the VM) | Read-only checks on the VM over SSH | Local files |
| `backup-host.sh` | Encrypted copy of the VM's secrets and gateway files | Local files |
| `adoption_checks.py` | Configuration, plan review, preflight, state verification | No |
| `apply-adoption.ps1` | **The import** | **Terraform state** |

### Set up once per machine

Copy `adoption.example.json` to `~/.docstore/adoption.json`, outside the
repository, and set `ssh_key` to the path of the VM's private key. The key is
used where it is and never copied. No passphrase or token belongs in this file;
unknown settings are refused. Another location can be given with `--config`
(shell and Python), `-Config` (PowerShell) or `DOCSTORE_ADOPTION_CONFIG`.

The public IP and region come from `terraform.tfvars`, and the API key's path
from `~/.oci/config`. The machine needs Python, Terraform and the OCI CLI on
`PATH`, Git Bash, and an initialized `envs/production`.

Run the commands below from the repository root. PowerShell blocks assume:

```powershell
$s = '.\infra\terraform\scripts\adoption'
```

and Git Bash blocks:

```bash
s=infra/terraform/scripts/adoption
```

Replace `<hash>` with the SHA-256 of the reviewed plan, from the
[Phase 2C.5 record](HW3-M2-TERRAFORM.md#adoption-preview-phase-2c5) or from the
newest preview.

## Order

| Step | Who | Section |
| --- | --- | --- |
| 1. Certificate is healthy | Operator | [Timing](#0-timing) |
| 2. Pre-import health baseline | Operator | [Health](#4-health-checks) |
| 3. Host files backed up and verified | Operator | [Host backup](#2-host-files-backup) |
| 4. Boot volume backup `AVAILABLE` | Operator | [Boot volume](#1-boot-volume-backup) |
| 5. Plan reviewed and signed off | Teammate | [Review](#3-reviewer-checklist) |
| 6. Explicit approval and a window | Owner | |
| 7. Import and verification | Operator | [Import](#6-import) |
| 8. Post-import health | Operator | [Health](#4-health-checks) |

### How the 2026-12-01 run went

| Step | Outcome |
| --- | --- |
| Certificate | Valid until 2026-12-05; renewal not yet verified |
| Health baseline, host check | Saved, passed |
| Host backup | Verified (entry count reported, not saved) |
| Boot volume backup | `AVAILABLE` |
| Reviewer sign-off | Approval [confirmed by the operator](HW3-M2-TERRAFORM.md#review-record); formal hash-specific sign-off not recorded on the PR |
| Owner approval | The owner ran the import |
| Import | `6 imported, 0 added, 0 changed, 0 destroyed`; verification result reported, not saved |
| Post-import checks | Saved, unchanged |

For another run: record the sign-off as an **Approve** review on the pull request
naming the plan hash, and copy the script's console output into the local store,
because only the apply step is logged.

## 0. Timing

- The reviewed plan is accepted for **24 hours**. If the review takes longer,
  make a new plan ([Remaking the plan](#remaking-the-plan)).
- The certificate served on 2026-11-30 expires **2026-12-05 08:19 UTC** and
  automatic renewal is unverified. From 2026-12-02, check the served date
  (`health-check.ps1` prints it). If it has not moved by 2026-12-03, fix renewal
  first ([DEPLOYMENT.md](DEPLOYMENT.md#certificate-renewal)) and do not combine
  that work with the import.
- From the fresh inventory to the end of the import: no deployment, no console
  change, one operator.

## 1. Boot volume backup

This creates a billable-class resource in OCI. Do it only with approval.

### Check cost and quota first

Oracle's [Always Free page](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
(read 2026-11-30) allows **five volume backups in total**, boot and block
combined, in the home region.

1. Console, profile menu, **Tenancy**: the home region is US East (Ashburn).
2. **Billing & Cost Management, Upgrade and manage payment**: note whether the
   account is Free Tier or Pay As You Go.
3. **Cost Analysis**: note the current month-to-date cost.
4. Count existing backups (PowerShell; the CLI asks for the passphrase each
   time):
   ```powershell
   $tfvars = Get-Content .\infra\terraform\envs\production\terraform.tfvars -Raw
   $t = [regex]::Match($tfvars, 'ocid1\.tenancy\.[a-z0-9.\-]+').Value
   (oci iam region-subscription list | ConvertFrom-Json).data | Format-Table
   $boot  = oci bv boot-volume-backup list --compartment-id $t --all | ConvertFrom-Json
   $block = oci bv backup list --compartment-id $t --all | ConvertFrom-Json
   "boot volume backups:  $(@($boot.data  | Where-Object { $_ }).Count)"
   "block volume backups: $(@($block.data | Where-Object { $_ }).Count)"
   oci limits resource-availability get --compartment-id $t --service-name block-storage --limit-name backup-count
   ```
5. **Continue only if the two counts add up to 4 or fewer.** The last command
   shows the service limit, which is far larger than the free allowance and does
   not replace the count.

**Cost.** Within the five, none is expected. Beyond them, or if the allowance
does not apply, backups are kept in Object Storage. Its list price in the earlier
audit is 0.0255 USD per GB-month, so about 1.3 USD a month for 50 GB. That this
is the rate charged for volume backups is **not confirmed**: Oracle's pricing
pages could not be read. A backup can be larger than the volume.

### Create it

1. On the VM: `sudo sync`. Do **not** stop or reboot the instance.
2. Console, **Storage, Block Storage, Boot Volumes**, select
   `document-storage-api (Boot Volume)`.
3. **Backups, Create Boot Volume Backup**.
4. Name `document-storage-api-pre-adoption-<YYYYMMDD>`, type **Full**. Assign no
   backup policy.
5. **Create boot volume backup**, then wait until the state is **Available**.
6. Record the name, time and state. Check Cost Analysis again a day later.

A backup of a running instance is crash-consistent: it is like the disk after a
power cut. The application keeps its documents in Dropbox, not on this disk.

## 2. Host files backup

Covers `.env` and `secrets/` (the Google Calendar token) in the application
directory, `/etc/nginx` (including `.htpasswd`), `/etc/letsencrypt`
(certificates, keys, Certbot account and renewal settings), the renewal cron
file, firewall rules and release state if present.

In **Git Bash**:

```bash
bash $s/backup-host.sh
```

It asks for the SSH key passphrase (if the key has one), then a **new** backup
passphrase, then that passphrase again to verify.

The VM's files go through SSH straight into `gpg`, so no unencrypted archive is
written on either machine. The output is named `.partial` until it decrypts and
lists every required file; a failed or incomplete run removes it. Accept only
`BACKUP VERIFIED`.

If SSH reports `UNPROTECTED PRIVATE KEY FILE`, move the key into `~/.ssh`, limit
it to your own account and update `ssh_key`.

- The file is in `host-backups/` in the local store (`~/.docstore`). Put a second
  copy on an encrypted removable drive. Not in the repository, email, chat or a
  synced folder.
- Keep the passphrase in a password manager. Without it the backup is useless.
- Record the file name and SHA-256. Delete old copies once they are not needed.

### Restoring one file

Decrypt only what is needed, on your machine, then copy it to the VM:

```bash
mkdir -p ~/.docstore/restore && cd ~/.docstore/restore
gpg --no-symkey-cache -d ../host-backups/<file>.tar.gz.gpg | tar -xzf - etc/nginx/.htpasswd
```

This writes the file unencrypted. Reinstall it with the owner and mode in
[DEPLOYMENT.md](DEPLOYMENT.md#credentials-where-they-live), run `sudo nginx -t`
before any reload, then delete `~/.docstore/restore`. Restoring
`/etc/letsencrypt` needs its symlinks: extract the whole directory on the VM,
not single files.

## 3. Reviewer checklist

The reviewer must not be the operator. Send them `adopt-preview.log` and the
plan's SHA-256 **privately**: the log holds OCIDs, an email address, IP addresses
and the SSH public key.

**The plan as a whole**

- [ ] The summary is exactly `Plan: 6 to import, 0 to add, 0 to change, 0 to destroy.`
- [ ] Six blocks say `will be imported`: VCN, internet gateway, default route
      table, default security list, subnet, instance. Nothing else.
- [ ] No resource line starts with `+`, `~`, `-` or `-/+`. The only `+` lines
      are the five **outputs** (`instance_id`, `public_ip`, `private_ip`,
      `vcn_id`, `subnet_id`), which are stored in state only.
- [ ] No `Warning:` or `Error:`.

**Network**

- [ ] Ingress is exactly: TCP 22, 80, 443 from anywhere; ICMP type 3 code 4 from
      anywhere; ICMP type 3 (code `-1`, meaning any) from `10.0.0.0/16`. No 8000.
- [ ] One egress rule, all protocols.
- [ ] One route, `0.0.0.0/0` to the internet gateway.
- [ ] The subnet uses that route table and only that security list.

**VM**

- [ ] `document-storage-api`, `RUNNING`, `VM.Standard.E2.1.Micro`, availability
      domain 2, `FAULT-DOMAIN-1`, boot volume 50 GB.
- [ ] The public IP is the one in [DEPLOYMENT.md](DEPLOYMENT.md).
- [ ] `metadata` holds only SSH public keys, and the team recognises each one.
- [ ] The instance and VCN IDs match what the console shows.

**Configuration** (`infra/terraform/envs/production/main.tf`)

- [ ] Every resource has `prevent_destroy = true`.
- [ ] The only `ignore_changes` is the instance's source image, and a
      postcondition still checks it.
- [ ] The instance declares no `create_vnic_details` and no `metadata`.
      (`assign_private_dns_record = false` appears in the plan's values. That is
      what OCI reports; do not add it to the configuration.)

**Sign-off:** name, date, plan SHA-256, approve or reject, comments.

## 4. Health checks

Before the import, from your own machine (not the VM). PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $s\health-check.ps1 -Label pre -User <gateway login>
```

Git Bash:

```bash
bash $s/host-check.sh pre
```

After the import, the same with `-Label post` and `post`. Both compare with the
`pre` run and fail if there is none.

**Expected, both times:** `/`, `/health`, `/docs`, `/openapi.json` 200;
`/health/provider` and `/files` 401 without a login, `/health/provider` 200 with
one; HTTP 301; port 8000 no answer (`000`); one listener on `127.0.0.1:8000`;
local health 200; Nginx valid; services active. After the import, `booted_at`,
`commit`, the container's start time and restart count, and the certificate are
unchanged. Only disk and memory figures may differ.

## 5. Abort conditions and recovery

### Do not start if

- Any gate in `apply-adoption.ps1` fails.
- The reviewer has not approved this exact hash.
- A deployment or console change happened since the plan, or is under way.
- Either backup is missing or unverified. **The script does not check this.**
- A pre-import health check fails.
- The certificate is within two days of expiry.

To see the boot volume backup in the inventory that `check-oci.ps1` collected:

```powershell
(Get-Content $env:USERPROFILE\.docstore\inventory\boot-backups.json -Raw | ConvertFrom-Json).data |
  Select-Object 'display-name', type, 'lifecycle-state'
```

### Rules that always apply

- Never "fix" an OCI resource to make Terraform agree.
- Never run `terraform destroy`.
- Never apply any plan except the reviewed one. A plan that **creates** a default
  route table or security list would overwrite the live rules.
- Never retry a failed apply. Terraform saves state even when an apply fails.

### If something goes wrong

| What you see | Action |
| --- | --- |
| `nothing was applied` | Safe. Fix the cause (often an old inventory or a mistyped passphrase) and start the step again |
| `terraform apply failed` | Do not retry. Keep the log and the state backup. The state may list all six resources even so. [Undo the import](#undoing-the-import) and start from a new preview |
| `State backup failed` | The import happened. Run nothing else, fix why the backup folder cannot be written, then [finish by hand](#finishing-by-hand) |
| `The verification plan failed` | The state is imported and backed up. Restore access (key, network), then [finish by hand](#finishing-by-hand). Nothing needs undoing for this alone |
| `Terraform could not save state` | Keep `errored.tfstate`; it is also copied to `backups`. Nothing in OCI changed. [Undo the import](#undoing-the-import) |
| The apply summary is not as expected | Stop. Keep everything. Compare the log with OCI before any other command |
| State verification fails | [Undo the import](#undoing-the-import) |
| Strict check rejects the verification plan | Do **not** apply it: it can propose reverting a change made in OCI after the plan, for example removing a firewall rule. Keep `verify.tfplan`, find out who changed what, then undo, or correct the configuration in review |
| The script was interrupted (Ctrl+C, closed window, power loss) | If there is no state file, nothing was imported: start again. If there is one, the script made **no backup**: copy it first. Then [undo](#undoing-the-import), or [finish by hand](#finishing-by-hand) |
| `Error acquiring the state lock` | Make sure no `terraform` process is running before `terraform force-unlock <ID>` |
| A health check fails afterwards | The import writes nothing to OCI or the VM, so investigate it on its own: [DEPLOYMENT.md](DEPLOYMENT.md#investigating-a-failure) |
| State file lost or damaged after success | `terraform state push <backup file>`, or undo and import again |
| The VM or its disk is damaged | Not an expected result of an import. Restore the boot volume backup to a **new** boot volume (availability domain 2) and decide separately how to use it |

Restoring a boot volume does not by itself restore the service. A replacement
instance gets a new ephemeral IP, which breaks the certificate, the Nginx
`server_name` and the deploy secrets. Whether the existing instance's boot volume
can be replaced while keeping its IP has not been checked.

### Finishing by hand

For an import that happened but whose backup or verification did not. From the
repository root, with `$s` set as above. Every step must pass; if the state
verification or the strict check fails, stop and undo or investigate.

```powershell
& {
  $ErrorActionPreference = 'Stop'
  . $s\common.ps1
  $cfg = Get-AdoptionSettings
  Assert-NoOverrides
  $stamp = Get-Date -Format yyyyMMddTHHmmss

  Invoke-Adoption backup-state "$($cfg.state_backups)/by-hand-$stamp.tfstate"
  if ($LASTEXITCODE -ne 0) { throw 'No state backup. Stop.' }

  $applied = Get-ChildItem "$($cfg.state_backups)/adopt-applied-*.tfplan" | Select-Object -Last 1
  $plan = if (Test-Path $cfg.plan) { $cfg.plan } else { $applied.FullName }
  Invoke-Adoption state --plan $plan
  if ($LASTEXITCODE -ne 0) { throw 'State verification failed. Undo the import.' }

  $imports = Join-Path $cfg.terraform_dir 'imports.tf'
  if (Test-Path $imports) { Move-Item $imports $cfg.applied_imports }
  if (Test-Path $cfg.plan) { Move-Item $cfg.plan "$($cfg.state_backups)/adopt-applied-$stamp.tfplan" }

  $secure = Read-Host 'OCI API key passphrase' -AsSecureString
  Invoke-WithPassphrase $secure $cfg.oci_key_file {
    & terraform "-chdir=$($cfg.terraform_dir)" plan -input=false -no-color "-out=$($cfg.verify_plan)"
  }
  if ($LASTEXITCODE -ne 0) { throw 'The verification plan failed.' }
  Invoke-Adoption check-plan $cfg.verify_plan
  if ($LASTEXITCODE -ne 0) { throw 'Rejected. Do NOT apply verify.tfplan.' }
  Remove-Item $cfg.verify_plan
  'IMPORT VERIFIED BY HAND'
}
```

### Undoing the import

This only makes Terraform forget. No cloud resource is touched. In
`infra\terraform\envs\production`:

```powershell
$dir = "$env:USERPROFILE\.docstore\terraform\production"
$stamp = Get-Date -Format yyyyMMddTHHmmss
foreach ($file in "$dir\production.tfstate", "$dir\adopt.tfplan", "$dir\verify.tfplan", '.\errored.tfstate') {
  if (Test-Path $file) { Move-Item $file "$dir\backups\abandoned-$stamp-$(Split-Path $file -Leaf)" }
}
if (Test-Path "$dir\imports.tf.applied") { Move-Item "$dir\imports.tf.applied" .\imports.tf }
```

## 6. Import

### How a stale plan is prevented

Terraform alone is **not** enough here. When it applies a saved import plan it
writes the values captured in that plan and does not read the resources again.
Its "Saved plan is stale" error compares only state, so it cannot see a change
made in OCI after planning (read from Terraform 1.17.2's source, not
reproduced). `apply-adoption.ps1` therefore stops unless:

| Gate | Catches |
| --- | --- |
| The plan's SHA-256 equals the reviewed one | A different or remade plan |
| The time recorded inside the plan is at most 24 hours old | A forgotten plan, even if the file was copied or touched |
| The safety checker accepts it | Any change, drift or failed check |
| The initialized backend writes to the configured state file | Checking one state file and writing another |
| No state file, `errored.tfstate`, applied imports or `verify.tfplan` | An earlier or partial attempt |
| Configuration, lock file and `terraform.tfvars` equal those in the plan | An edit since the review |
| The inventory is under 30 minutes old and newer than the plan | Checking against old facts |
| Live values match the plan; the network has the same members | A console change since planning |
| No `TF_VAR_`, `TF_LOG`, provider override or similar variable | Other settings than reviewed, or secrets in logs |
| You type `IMPORT 6` | Running it by accident |
| A read-only OCI call succeeds with the passphrase | A mistyped passphrase leaving state behind |

The automated gates run twice: before the confirmation, and again immediately
before the apply. The comparison covers the main attributes of the six
resources, the VNIC and the boot volume, not every field. The verification plan
afterwards reads everything.

**What the gates cannot see:** a change made in OCI after `check-oci.ps1` ran. The
rehearsal showed the import then goes through, and only the verification plan
rejects it. Keep the window closed to console changes, and run the commands below
one straight after another.

The passphrase is in the environment only while the commands that need it run.
It is not written to disk or passed as an argument.

### Commands

In your own PowerShell window, in the approved window:

```powershell
# 1. Fresh inventory (read-only; asks for the passphrase)
powershell -NoProfile -ExecutionPolicy Bypass -File $s\check-oci.ps1

# 2. All gates, nothing applied
powershell -NoProfile -ExecutionPolicy Bypass -File $s\apply-adoption.ps1 -ReviewedSha256 <hash> -CheckOnly

# 3. The import. Only with approval, and only after step 2 ends with CHECK ONLY: all gates passed
powershell -NoProfile -ExecutionPolicy Bypass -File $s\apply-adoption.ps1 -ReviewedSha256 <hash>
```

Step 3 runs the gates again, asks for confirmation and the passphrase, then:

1. `terraform apply` on the saved plan only, logged to the state folder.
2. `terraform state pull` into `backups\`, also if the apply failed.
3. Requires `6 imported, 0 added, 0 changed, 0 destroyed`.
4. Checks the state holds exactly the six addresses, with the intended IDs,
   names and compartment, and for the VM its addresses and boot volume.
5. Moves `imports.tf` and the used plan out of the way.
6. Makes a fresh plan and requires the strict checker (no `--allow-import`) to
   accept it, then deletes that plan.

Success ends with `IMPORT VERIFIED`.

To look at the state yourself afterwards, in `envs\production`:
`terraform state list` shows exactly:

```text
oci_core_default_route_table.this
oci_core_default_security_list.this[0]
oci_core_instance.api
oci_core_internet_gateway.this
oci_core_subnet.public
oci_core_vcn.this
```

Then copy the state backup to the encrypted removable drive.

### Remaking the plan

Needed after 24 hours, or after any change to OCI or the configuration. It needs
a new review and a new hash. Run `check-oci.ps1` before the review command, so
that it compares with current identities.

```powershell
Remove-Item $env:USERPROFILE\.docstore\terraform\production\adopt.tfplan
powershell -NoProfile -ExecutionPolicy Bypass -File $s\preview-adoption.ps1
python -I $s\adoption_checks.py review
```

The preview prints the new SHA-256.

## 7. After the import

- The state is `production.tfstate` in `~/.docstore/terraform/production/`. It is
  the only record of what Terraform manages. Keep a second copy of it and of the
  host backup on an encrypted removable drive.
- `imports.tf` is gone from `envs/production` and must stay out. The applied copy
  is beside the state, for [undoing the import](#undoing-the-import).
- Change the six resources only through reviewed configuration, not the console.
- Copy the state after any command that writes it.

### Check that nothing differs

Reads OCI, changes nothing in OCI and writes no state. It saves the plan output
and the checker's verdict in the local store. Run it from the repository root in
your own window, with `$s` set as above. It has the same steps as the end of the
import, plus logging; this block itself has not been run.

```powershell
& {
  $ErrorActionPreference = 'Stop'
  . $s\common.ps1
  $cfg = Get-AdoptionSettings
  Assert-NoOverrides
  $stamp = Get-Date -Format yyyyMMddTHHmmss
  $log = "$($cfg.production_store)/nochange-$stamp.log"
  $secure = Read-Host 'OCI API key passphrase' -AsSecureString
  Invoke-WithPassphrase $secure $cfg.oci_key_file {
    Invoke-Adoption run-logged --log $log terraform "-chdir=$($cfg.terraform_dir)" plan -input=false -no-color "-out=$($cfg.verify_plan)"
  }
  if ($LASTEXITCODE -ne 0) { throw "The plan failed. Log: $log" }
  $verdict = Invoke-Adoption check-plan $cfg.verify_plan
  $code = $LASTEXITCODE
  $verdict
  "checker exit $code", $verdict | Add-Content -Encoding utf8 $log
  if ($code -ne 0) { throw "Rejected. Do NOT apply verify.tfplan. Log: $log" }
  Remove-Item $cfg.verify_plan
  "NO CHANGE. Evidence: $log"
}
```

The plan should say `No changes`, and the checker `ACCEPTED`. The log holds
identifiers: keep it out of the repository, chat and pull requests.
