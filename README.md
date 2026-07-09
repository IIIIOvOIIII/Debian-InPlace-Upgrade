# Debian In-Place Upgrade Helpers

Small SSH-based helpers for major Debian release upgrades:

- `debian_upgrade_11to12.py`: Debian 11 Bullseye to Debian 12 Bookworm
- `debian_upgrade_12to13.py`: Debian 12 Bookworm to Debian 13 Trixie

The scripts are intended for remote servers where you want a repeatable
pre-check, apt source migration, dry-run simulation, upgrade, reboot wait, and
post-check flow.

Optional vCenter snapshot support is built into both scripts, but it is disabled
by default. It only runs when you pass `--with-vcenter-snapshot` and provide your
own vCenter credentials plus a hostname-to-VM mapping file.

## What They Do

Each script runs these steps on the target host over SSH:

1. Check OS version, disk space, package state, held packages, apt sources,
   running services, kernel, memory, routing, DNS, failed services, firewall,
   bootloader, and current apt update status.
2. Back up apt source files and package selections.
3. Temporarily disable third-party apt source files.
4. Write official Debian sources for the target release.
5. In dry-run mode, simulate the minimal and full upgrade, then restore the
   original sources.
6. In upgrade mode, run apt update, minimal upgrade, full-upgrade, cleanup, and
   optional reboot.
7. Run post-checks for version, kernel, dpkg audit, failed services, SSH,
   external connectivity, boot errors, and disk usage.
8. If vCenter support is explicitly enabled, create a pre-upgrade snapshot
   before any apt changes. If `--delete-vcenter-snapshot-after-success` is also
   passed, delete the run-created snapshot only after post-checks pass.

## Requirements

- Python 3.8+
- SSH access to the target host
- Root SSH access to the target host. The default is `SSH_USER=root`.
- A real backup or snapshot plan before production use

For optional vCenter snapshots:

- vCenter REST API access from the machine running this script.
- A vCenter user with permission to authenticate, read/list VMs, create
  snapshots, and delete snapshots if you enable auto-deletion.
- Environment variables `VCENTER_HOST`, `VCENTER_USER`, and `VCENTER_PASSWORD`.
- A JSON mapping file passed by `--vcenter-map` or `VCENTER_VM_MAP`.
- If your vCenter uses a private/self-signed certificate, either install the CA
  locally or pass `--vcenter-insecure`.

## Usage

Dry-run first:

```bash
python3 debian_upgrade_12to13.py debian-host.example.com --dry-run
```

Run the upgrade and reboot:

```bash
python3 debian_upgrade_12to13.py debian-host.example.com --force
```

Upgrade without rebooting:

```bash
python3 debian_upgrade_12to13.py debian-host.example.com --force --skip-reboot
```

Use a specific SSH user and key:

```bash
SSH_USER=root \
SSH_IDENTITY_FILE=~/.ssh/id_ed25519 \
python3 debian_upgrade_12to13.py debian-host.example.com --dry-run
```

## Optional vCenter Snapshots

vCenter support is an opt-in adapter. The public version contains no built-in
vCenter hostnames, credentials, VM IDs, or environment-specific matching rules.
You provide those details at runtime.

Create a mapping file:

```json
{
  "hosts": {
    "debian-host.example.com": {
      "vm_id": "vm-example-id"
    }
  }
}
```

If you prefer matching by VM name, use `vm_name` instead. The script will call
the generic vCenter VM list endpoint to resolve the VM ID:

```json
{
  "hosts": {
    "debian-host.example.com": {
      "vm_name": "Debian Host"
    }
  }
}
```

Run a dry-run with vCenter config validation only. This does not create a
snapshot:

```bash
VCENTER_HOST=vcenter.example.com \
VCENTER_USER=administrator@example.com \
VCENTER_PASSWORD=REPLACE_WITH_VCENTER_PASSWORD \
python3 debian_upgrade_12to13.py debian-host.example.com \
  --dry-run \
  --with-vcenter-snapshot \
  --vcenter-map ./vcenter_vm_map.json
```

Run the upgrade and create a pre-upgrade snapshot:

```bash
VCENTER_HOST=vcenter.example.com \
VCENTER_USER=administrator@example.com \
VCENTER_PASSWORD=REPLACE_WITH_VCENTER_PASSWORD \
python3 debian_upgrade_12to13.py debian-host.example.com \
  --force \
  --with-vcenter-snapshot \
  --vcenter-map ./vcenter_vm_map.json
```

Delete the snapshot after successful post-checks:

```bash
VCENTER_HOST=vcenter.example.com \
VCENTER_USER=administrator@example.com \
VCENTER_PASSWORD=REPLACE_WITH_VCENTER_PASSWORD \
python3 debian_upgrade_12to13.py debian-host.example.com \
  --force \
  --with-vcenter-snapshot \
  --delete-vcenter-snapshot-after-success \
  --vcenter-map ./vcenter_vm_map.json
```

By default, snapshots are kept for rollback. Auto-deletion only happens when all
post-checks pass and vCenter returns a snapshot ID that can be deleted safely.

If your environment uses different vCenter endpoints, inventory rules, folders,
datacenters, tags, or permissions, customize the `VCenterRestClient` and
`load_vcenter_snapshot_config()` functions in the script before using it.

## Optional SMS Notification

The scripts can send Free Mobile SMS notifications on failures or warning
outcomes if these variables are set:

```bash
export FREE_MOBILE_SMS_USER="your-user"
export FREE_MOBILE_SMS_PASS="your-password"
```

If they are not set, SMS is skipped.

## Safety Notes

Major OS upgrades can break boot, networking, package repositories, application
runtimes, or remote access. Always:

- Run `--dry-run` first.
- Review package removals carefully.
- Make a backup or VM snapshot before upgrading.
- Know how to access the host console if SSH does not return.
- Re-enable or migrate third-party apt repositories only after the base OS
  upgrade is healthy.

These helpers are automation examples, not a substitute for a tested change
plan for your own environment.
