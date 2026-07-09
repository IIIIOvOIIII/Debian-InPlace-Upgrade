# Debian In-Place Upgrade Helpers

Small SSH-based helpers for major Debian release upgrades:

- `debian_upgrade_11to12.py`: Debian 11 Bullseye to Debian 12 Bookworm
- `debian_upgrade_12to13.py`: Debian 12 Bookworm to Debian 13 Trixie

The scripts are intended for remote servers where you want a repeatable
pre-check, apt source migration, dry-run simulation, upgrade, reboot wait, and
post-check flow.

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

## Requirements

- Python 3.8+
- SSH access to the target host
- Root SSH access to the target host. The default is `SSH_USER=root`.
- A real backup or snapshot plan before production use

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
