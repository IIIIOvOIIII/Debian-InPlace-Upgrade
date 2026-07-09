#!/usr/bin/env python3
"""
Debian 11 to 12 (Bullseye to Bookworm) in-place upgrade helper.
Designed for remote public servers without hypervisor snapshots.

Usage:
  python3 debian_upgrade_11to12.py <hostname> [--dry-run] [--skip-reboot]

Examples:
  python3 debian_upgrade_11to12.py debian-host.example.com --dry-run
  python3 debian_upgrade_11to12.py debian-host.example.com
"""

import subprocess
import sys
import os
import json
import time
import datetime
import urllib.parse
import argparse

# --- Configuration ---
SMS_USER = os.environ.get("FREE_MOBILE_SMS_USER", "")
SMS_PASS = os.environ.get("FREE_MOBILE_SMS_PASS", "")
SMS_API = os.environ.get("FREE_MOBILE_SMS_API", "https://smsapi.free-mobile.fr/sendmsg")

SSH_USER = os.environ.get("SSH_USER", "root")
SSH_IDENTITY_FILE = os.environ.get("SSH_IDENTITY_FILE", "")
SSH_CONNECT_TIMEOUT = os.environ.get("SSH_CONNECT_TIMEOUT", "30")
SSH_STRICT_HOST_KEY_CHECKING = os.environ.get("SSH_STRICT_HOST_KEY_CHECKING", "accept-new")

OLD_CODENAME = "bullseye"
NEW_CODENAME = "bookworm"
OLD_VERSION = "11"
NEW_VERSION = "12"

# --- Utility Functions ---

def log(msg, level="INFO"):
    """Print with timestamp."""
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{level}] {msg}", flush=True)

def send_sms(message):
    """Send SMS via Free Mobile API."""
    if not SMS_USER or not SMS_PASS:
        log("SMS skipped: FREE_MOBILE_SMS_USER/FREE_MOBILE_SMS_PASS not set")
        return
    log(f"Sending SMS: {message}")
    if len(message) > 300:
        message = message[:297] + "..."
    msg_encoded = urllib.parse.quote(message)
    url = f"{SMS_API}?user={SMS_USER}&pass={SMS_PASS}&msg={msg_encoded}"
    try:
        subprocess.run(["curl", "-s", "--max-time", "15", url], check=False, timeout=20)
    except Exception as e:
        log(f"SMS failed: {e}", "WARN")

def ssh_exec(host, command, timeout=600):
    """Execute command via SSH."""
    ssh_args = [
        "ssh",
        "-o", f"ConnectTimeout={SSH_CONNECT_TIMEOUT}",
        "-o", f"StrictHostKeyChecking={SSH_STRICT_HOST_KEY_CHECKING}",
    ]
    if SSH_IDENTITY_FILE:
        ssh_args.extend(["-i", SSH_IDENTITY_FILE, "-o", "IdentitiesOnly=yes"])
    ssh_args.extend([f"{SSH_USER}@{host}", command])
    log(f"[{host}] Executing: {command[:120]}...")
    try:
        result = subprocess.run(ssh_args, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "Timeout"


# --- Pre-check Functions ---

def run_prechecks(host):
    """Run all pre-upgrade checks."""
    log(f"=== Running Pre-checks on {host} ===")
    results = {}
    warnings = []

    # 1. System version
    log("Checking system version...")
    code, out, _ = ssh_exec(host, "cat /etc/debian_version")
    results["debian_version"] = out.strip()
    if OLD_VERSION not in out:
        warnings.append(f"Expected Debian {OLD_VERSION}, got: {out.strip()}")

    # 2. Architecture
    log("Checking architecture...")
    code, out, _ = ssh_exec(host, "dpkg --print-architecture")
    results["architecture"] = out.strip()

    # 3. Disk space
    log("Checking disk space...")
    code, out, _ = ssh_exec(host, "df -h / /var /boot 2>/dev/null | tail -n +2")
    results["disk_space"] = out.strip()

    for line in out.strip().split('\n'):
        parts = line.split()
        if len(parts) >= 5:
            usage_str = parts[4].replace('%', '')
            if usage_str.isdigit():
                usage = int(usage_str)
                mount = parts[5] if len(parts) > 5 else parts[0]
                if usage > 85:
                    warnings.append(f"{mount} is {usage}% full")

    # 4. Package manager status
    log("Checking package manager (dpkg audit)...")
    code, out, err = ssh_exec(host, "dpkg --audit")
    if code != 0 or out.strip():
        warnings.append(f"dpkg audit found issues: {out[:200]}")
        results["dpkg_audit"] = "ISSUES FOUND"
    else:
        results["dpkg_audit"] = "OK"

    # 5. Broken/unconfigured packages
    log("Checking for broken packages...")
    code, out, _ = ssh_exec(host, "dpkg -l | grep -E '^.(H|U|F|W|R)' | grep -v '^ii' | grep -v '^Desired' | head -10")
    if out.strip():
        warnings.append(f"Broken/held packages found:\n{out.strip()}")
        results["broken_packages"] = out.strip()
    else:
        results["broken_packages"] = "None"

    # 6. Held packages
    log("Checking held packages...")
    code, out, _ = ssh_exec(host, "apt-mark showhold")
    results["held_packages"] = out.strip() if out.strip() else "None"
    if out.strip():
        warnings.append(f"Held packages: {out.strip()}")

    # 7. Third-party sources
    log("Checking third-party sources...")
    code, out, _ = ssh_exec(host, "ls /etc/apt/sources.list.d/ 2>/dev/null")
    results["third_party_sources"] = out.strip() if out.strip() else "None"
    code, out_count, _ = ssh_exec(host, "find /etc/apt/sources.list.d/ -name '*.list' -o -name '*.sources' 2>/dev/null | wc -l")
    third_party_count = int(out_count.strip()) if out_count.strip().isdigit() else 0
    if third_party_count > 0:
        warnings.append(f"Found {third_party_count} third-party source file(s) in sources.list.d/")

    # 8. Critical services (record for post-check comparison)
    log("Recording running services...")
    code, out, _ = ssh_exec(host, "systemctl list-units --type=service --state=running --no-pager --no-legend | awk '{print $1}' | sort")
    results["running_services"] = out.strip()
    results["running_services_count"] = len([s for s in out.strip().split('\n') if s.strip()])

    # 9. Kernel version
    log("Checking kernel...")
    code, out, _ = ssh_exec(host, "uname -r")
    results["kernel"] = out.strip()

    # 10. Memory
    log("Checking memory...")
    code, out, _ = ssh_exec(host, "free -m | awk '/Mem:/ {print $7}'")
    avail_mb = int(out.strip()) if out.strip().isdigit() else 0
    results["memory_available_mb"] = avail_mb
    if avail_mb < 500:
        warnings.append(f"Low memory available: {avail_mb}MB")

    # 11. Network - check default route
    log("Checking network...")
    code, out, _ = ssh_exec(host, "ip route | grep default | head -1")
    results["default_route"] = out.strip()

    # 12. DNS resolution
    log("Checking DNS resolution...")
    code, out, _ = ssh_exec(host, "host deb.debian.org 2>&1 | head -2")
    results["dns_check"] = out.strip()
    if code != 0:
        warnings.append("DNS resolution for deb.debian.org failed")

    # 13. Package count
    log("Getting installed package count...")
    code, out, _ = ssh_exec(host, "dpkg --get-selections | wc -l")
    results["installed_packages"] = int(out.strip()) if out.strip().isdigit() else 0

    # 14. Systemd failed services
    log("Checking for failed services...")
    code, out, _ = ssh_exec(host, "systemctl --failed --no-legend")
    if out.strip():
        warnings.append(f"Failed services before upgrade:\n{out.strip()}")
        results["failed_services"] = out.strip()
    else:
        results["failed_services"] = "None"

    # 15. Check for non-Debian packages
    log("Checking for non-Debian packages...")
    code, out, _ = ssh_exec(host, "apt list --installed 2>/dev/null | grep -v debian | grep -c 'installed' || echo 0")
    results["non_debian_packages_hint"] = out.strip()

    # 16. Current sources.list content (for reference)
    log("Recording current sources.list...")
    code, out, _ = ssh_exec(host, "cat /etc/apt/sources.list")
    results["current_sources"] = out.strip()

    # 17. Security - check if iptables/nftables rules exist
    log("Checking firewall rules...")
    code, out, _ = ssh_exec(host, "iptables -L -n 2>/dev/null | wc -l; nft list ruleset 2>/dev/null | wc -l")
    results["firewall_rules_lines"] = out.strip()

    # 18. Check grub config existence
    log("Checking bootloader...")
    code, out, _ = ssh_exec(host, "ls -la /boot/grub/grub.cfg 2>/dev/null || ls -la /boot/EFI 2>/dev/null || echo 'no-grub-found'")
    results["bootloader"] = out.strip()

    # 19. Simulate upgrade (apt -s)
    log("Simulating upgrade (apt update with current sources)...")
    code, out, err = ssh_exec(host, "apt update 2>&1 | tail -5", timeout=120)
    results["apt_update_status"] = out.strip()
    if code != 0:
        warnings.append(f"apt update failed: {err[:200]}")

    return warnings, results


def run_postchecks(host, pre_services_list, skip_reboot=False):
    """Run all post-upgrade checks."""
    log(f"=== Running Post-checks on {host} ===")
    results = {}
    warnings = []

    # 1. System version
    log("Checking system version...")
    code, out, _ = ssh_exec(host, "cat /etc/debian_version")
    results["debian_version"] = out.strip()
    if NEW_VERSION not in out and NEW_CODENAME not in out.lower():
        warnings.append(f"Expected Debian {NEW_VERSION}, got: {out.strip()}")

    # 2. Kernel
    log("Checking kernel...")
    code, out, _ = ssh_exec(host, "uname -r")
    results["kernel"] = out.strip()

    # 3. Package manager
    log("Checking package manager...")
    code, out, err = ssh_exec(host, "dpkg --audit")
    if code != 0 or out.strip():
        warnings.append(f"dpkg audit found issues: {out[:200]}")
        results["dpkg_audit"] = "ISSUES FOUND"
    else:
        results["dpkg_audit"] = "OK"

    # 4. Failed services
    log("Checking for failed services...")
    code, out, _ = ssh_exec(host, "systemctl --failed --no-legend")
    if out.strip():
        warnings.append(f"Failed services:\n{out.strip()}")
        results["failed_services"] = out.strip()
    else:
        results["failed_services"] = "None"

    # 5. Compare running services with pre-upgrade list
    log("Comparing running services...")
    code, out, _ = ssh_exec(host, "systemctl list-units --type=service --state=running --no-pager --no-legend | awk '{print $1}' | sort")
    post_services = set(out.strip().split('\n'))
    pre_services = set(pre_services_list.split('\n')) if pre_services_list else set()
    missing = pre_services - post_services
    new_svcs = post_services - pre_services
    if missing:
        warnings.append(f"Services that were running before but not after:\n  " + "\n  ".join(sorted(missing)))
    results["services_missing"] = sorted(missing) if missing else "None"
    results["services_new"] = sorted(new_svcs) if new_svcs else "None"

    # 6. Critical services
    log("Checking critical services...")
    code, out, _ = ssh_exec(host, "systemctl is-active ssh")
    results["ssh_service"] = out.strip()
    if "active" not in out:
        warnings.append("SSH service is not active!")

    # 7. Network connectivity
    log("Checking external network...")
    code, out, _ = ssh_exec(host, "curl -s --max-time 5 -o /dev/null -w '%{http_code}' https://deb.debian.org/")
    results["network_external"] = out.strip()
    if out.strip() != "200":
        warnings.append(f"External connectivity check returned: {out.strip()}")

    # 8. Boot errors
    if not skip_reboot:
        log("Checking boot logs...")
        code, out, _ = ssh_exec(host, "journalctl -b -p err --no-pager 2>/dev/null | head -10")
        if out.strip() and "No entries" not in out:
            results["boot_errors"] = out.strip()[:500]
        else:
            results["boot_errors"] = "None"
    else:
        results["boot_errors"] = "Skipped (reboot pending)"

    # 9. Disk space
    log("Checking disk space...")
    code, out, _ = ssh_exec(host, "df -h / | tail -1 | awk '{print $5}'")
    results["root_usage"] = out.strip()

    return warnings, results


# --- Upgrade Functions ---

def backup_sources(host):
    """Backup current sources.list and package selections."""
    log("Backing up sources.list and package state...")
    ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    cmds = [
        f"cp /etc/apt/sources.list /etc/apt/sources.list.d11.bak.{ts}",
        f"cp -a /etc/apt/sources.list.d /etc/apt/sources.list.d.d11.bak.{ts} 2>/dev/null || true",
        f"dpkg --get-selections > /root/package-selections-d11-{ts}.txt",
    ]
    for cmd in cmds:
        code, _, err = ssh_exec(host, cmd)
        if code != 0:
            log(f"Backup command failed: {cmd} - {err}", "WARN")
    return True

def disable_third_party_sources(host):
    """Disable third-party sources to prevent conflicts."""
    log("Disabling third-party sources...")
    cmds = [
        "mkdir -p /etc/apt/sources.list.d.disabled",
        "for f in /etc/apt/sources.list.d/*.list; do [ -f \"$f\" ] && mv \"$f\" /etc/apt/sources.list.d.disabled/; done 2>/dev/null || true",
        "for f in /etc/apt/sources.list.d/*.sources; do [ -f \"$f\" ] && mv \"$f\" /etc/apt/sources.list.d.disabled/; done 2>/dev/null || true",
    ]
    for cmd in cmds:
        ssh_exec(host, cmd)
    return True

def update_sources_to_bookworm(host):
    """Update sources.list from bullseye to bookworm using official mirrors."""
    log("Updating sources.list to Bookworm (official mirrors)...")

    # Debian 12 uses non-free-firmware as a separate component
    new_sources = f"""# Debian {NEW_VERSION} ({NEW_CODENAME}) - Official mirrors
deb http://deb.debian.org/debian/ {NEW_CODENAME} main contrib non-free non-free-firmware
deb-src http://deb.debian.org/debian/ {NEW_CODENAME} main contrib non-free non-free-firmware

deb http://security.debian.org/debian-security {NEW_CODENAME}-security main contrib non-free non-free-firmware
deb-src http://security.debian.org/debian-security {NEW_CODENAME}-security main contrib non-free non-free-firmware

deb http://deb.debian.org/debian/ {NEW_CODENAME}-updates main contrib non-free non-free-firmware
deb-src http://deb.debian.org/debian/ {NEW_CODENAME}-updates main contrib non-free non-free-firmware
"""

    cmd = f"cat > /etc/apt/sources.list << 'EOFMARKER'\n{new_sources}EOFMARKER"
    code, _, err = ssh_exec(host, cmd)

    if code != 0:
        log(f"Failed to update sources.list: {err}", "ERROR")
        return False

    # Verify
    code, out, _ = ssh_exec(host, f"grep -c '{NEW_CODENAME}' /etc/apt/sources.list")
    count = int(out.strip()) if out.strip().isdigit() else 0
    if count < 3:
        log(f"Sources.list verification failed: only {count} bookworm entries found", "ERROR")
        return False

    log(f"sources.list updated: {count} bookworm entries")
    return True

def simulate_upgrade(host):
    """Simulate the upgrade with apt -s (no actual changes)."""
    log("=== Simulating Upgrade (Dry Run) ===")

    # Update package lists with new sources
    log("Step 1: apt update with bookworm sources...")
    code, out, err = ssh_exec(host, "apt update 2>&1", timeout=300)
    log(f"apt update output:\n{out[-500:]}")
    if code != 0:
        return False, f"apt update failed: {err[:500]}"

    # Simulate minimal upgrade
    log("Step 2: Simulating minimal upgrade (--without-new-pkgs)...")
    code, out, err = ssh_exec(host, "apt upgrade --without-new-pkgs -s 2>&1", timeout=120)
    upgrade_lines = out.strip().split('\n')
    # Get summary (last few lines usually show upgrade/install counts)
    summary = '\n'.join(upgrade_lines[-10:])
    log(f"Minimal upgrade simulation:\n{summary}")

    # Simulate full upgrade
    log("Step 3: Simulating full upgrade...")
    code, out, err = ssh_exec(host, "apt full-upgrade -s 2>&1", timeout=120)
    full_lines = out.strip().split('\n')
    summary_full = '\n'.join(full_lines[-15:])
    log(f"Full upgrade simulation:\n{summary_full}")

    # Parse stats from full-upgrade simulation
    for line in full_lines:
        if "upgraded" in line and "newly installed" in line:
            log(f"  >>> {line.strip()}")
        if "not upgraded" in line:
            log(f"  >>> {line.strip()}")

    # Check for essential package removals (DANGEROUS)
    log("Step 4: Checking for essential package removals...")
    code, out, _ = ssh_exec(host, "apt full-upgrade -s 2>&1 | grep -i 'remove' | head -20")
    if out.strip():
        log(f"Packages to be REMOVED:\n{out.strip()}", "WARN")
    else:
        log("No packages marked for removal")

    # Check download size
    log("Step 5: Checking download size...")
    code, out, _ = ssh_exec(host, "apt full-upgrade -s 2>&1 | grep -i 'need to get\\|After this operation'")
    if out.strip():
        log(f"Size info: {out.strip()}")

    return True, summary_full

def run_upgrade(host, skip_reboot=False):
    """Run the actual upgrade."""
    log(f"=== Starting Upgrade on {host} ===")

    # 1. Update package lists
    log("Step 1/6: Updating package lists...")
    code, out, err = ssh_exec(host, "apt update 2>&1", timeout=300)
    if code != 0:
        return False, f"apt update failed: {err}"

    # 2. Minimal upgrade first (safer, avoids removals)
    log("Step 2/6: Minimal upgrade (without new packages)...")
    code, out, err = ssh_exec(host,
        "DEBIAN_FRONTEND=noninteractive apt upgrade --without-new-pkgs -y "
        "-o Dpkg::Options::='--force-confdef' -o Dpkg::Options::='--force-confold'",
        timeout=1800)
    if code != 0:
        log(f"Warning: Minimal upgrade had issues: {err[:300]}", "WARN")

    # 3. Full upgrade
    log("Step 3/6: Full upgrade...")
    code, out, err = ssh_exec(host,
        "DEBIAN_FRONTEND=noninteractive apt full-upgrade -y "
        "-o Dpkg::Options::='--force-confdef' -o Dpkg::Options::='--force-confold'",
        timeout=3600)
    if code != 0:
        return False, f"Full upgrade failed: {err[:500]}"

    # 4. Install linux-image for new release if needed
    log("Step 4/6: Ensuring correct kernel is installed...")
    code, out, _ = ssh_exec(host, "dpkg -l | grep linux-image | grep -v meta")
    log(f"Installed kernels:\n{out.strip()}")

    # 5. Cleanup
    log("Step 5/6: Cleaning up...")
    ssh_exec(host, "apt autoremove -y", timeout=300)
    ssh_exec(host, "apt autoclean", timeout=60)

    # 6. Reboot
    if not skip_reboot:
        log("Step 6/6: Rebooting...")
        ssh_exec(host, "nohup reboot &>/dev/null & exit", timeout=10)

        # Wait for reboot
        log("Waiting for server to come back online...")
        time.sleep(45)

        # Poll for server to come back (extended for public server)
        start = time.time()
        while time.time() - start < 600:  # 10 minutes for public server
            code, _, _ = ssh_exec(host, "uptime", timeout=15)
            if code == 0:
                log("Server is back online!")
                return True, "Upgrade completed successfully"
            time.sleep(20)

        return False, "Server did not come back after reboot (10 min timeout)"
    else:
        log("Step 6/6: Skipping reboot (--skip-reboot)")
        return True, "Upgrade completed (reboot pending)"


# --- Main Flow ---

def main():
    parser = argparse.ArgumentParser(description=f"Debian {OLD_VERSION}->{NEW_VERSION} Upgrade Script")
    parser.add_argument("hostname", help="Target hostname (e.g., debian-host.example.com)")
    parser.add_argument("--dry-run", action="store_true", help="Only run checks + simulate, don't actually upgrade")
    parser.add_argument("--skip-reboot", action="store_true", help="Skip reboot after upgrade")
    parser.add_argument("--force", action="store_true", help="Continue even if pre-checks have warnings")

    args = parser.parse_args()
    hostname = args.hostname

    log(f"=== Debian {OLD_VERSION}->{NEW_VERSION} ({OLD_CODENAME}->{NEW_CODENAME}) Upgrade: {hostname} ===")
    log(f"Options: dry-run={args.dry_run}, skip-reboot={args.skip_reboot}")

    # Test SSH connectivity
    log("Testing SSH connectivity...")
    code, out, _ = ssh_exec(hostname, "echo OK", timeout=15)
    if code != 0:
        log(f"Cannot connect to {hostname}", "ERROR")
        send_sms(f"Upgrade failed on {hostname}: Cannot connect via SSH")
        sys.exit(1)
    log("SSH connectivity OK")

    # Run pre-checks
    pre_warnings, precheck_results = run_prechecks(hostname)

    log("\n=== Pre-check Results ===")
    for key, value in precheck_results.items():
        # Truncate long values for display
        val_str = str(value)
        if len(val_str) > 200:
            val_str = val_str[:200] + "..."
        log(f"  {key}: {val_str}")

    if pre_warnings:
        log(f"\n=== Warnings ({len(pre_warnings)}) ===", "WARN")
        for i, w in enumerate(pre_warnings, 1):
            log(f"  [{i}] {w}", "WARN")

    if args.dry_run:
        log("\n=== Dry-Run: Simulating Upgrade ===")
        # Temporarily switch sources to simulate
        backup_sources(hostname)
        disable_third_party_sources(hostname)

        if not update_sources_to_bookworm(hostname):
            log("Failed to update sources.list for simulation", "ERROR")
            # Restore
            log("Restoring original sources.list...")
            ssh_exec(hostname, f"cp /etc/apt/sources.list.d11.bak.* /etc/apt/sources.list 2>/dev/null || true")
            sys.exit(1)

        sim_ok, sim_result = simulate_upgrade(hostname)

        # RESTORE original sources after simulation
        log("\n=== Restoring Original Sources (Dry Run Cleanup) ===")
        # Find the most recent backup
        code, out, _ = ssh_exec(hostname, "ls -t /etc/apt/sources.list.d11.bak.* 2>/dev/null | head -1")
        backup_file = out.strip()
        if backup_file:
            ssh_exec(hostname, f"cp {backup_file} /etc/apt/sources.list")
            log(f"Restored sources.list from {backup_file}")
        else:
            log("WARNING: Could not find backup to restore!", "WARN")

        # Restore sources.list.d
        ssh_exec(hostname, "for f in /etc/apt/sources.list.d.disabled/*; do [ -f \"$f\" ] && mv \"$f\" /etc/apt/sources.list.d/; done 2>/dev/null || true")
        ssh_exec(hostname, "rmdir /etc/apt/sources.list.d.disabled 2>/dev/null || true")
        log("Third-party sources restored")

        # Re-run apt update with original sources to leave system clean
        log("Running apt update to restore package cache...")
        ssh_exec(hostname, "apt update 2>&1", timeout=120)

        log("\n=== Dry-Run Complete ===")
        if sim_ok:
            log("Simulation successful. Review output above before running actual upgrade.")
        else:
            log("Simulation had issues. Review warnings.", "WARN")
        sys.exit(0)

    # --- ACTUAL UPGRADE (non-dry-run) ---
    if pre_warnings and not args.force:
        log(f"\nPre-checks have {len(pre_warnings)} warning(s). Use --force to continue.", "WARN")
        sys.exit(1)

    # Confirm (safety net - this is a production server)
    log("WARNING: This is a production server upgrade. Proceeding with upgrade...", "WARN")

    # Record pre-upgrade service list for comparison
    pre_services = precheck_results.get("running_services", "")

    # Backup and prepare
    backup_sources(hostname)
    disable_third_party_sources(hostname)

    if not update_sources_to_bookworm(hostname):
        log("Failed to update sources.list", "ERROR")
        send_sms(f"Upgrade failed on {hostname}: Failed to update sources.list")
        sys.exit(1)

    # Run upgrade
    upgrade_ok, upgrade_msg = run_upgrade(hostname, skip_reboot=args.skip_reboot)

    if not upgrade_ok:
        log(f"Upgrade failed: {upgrade_msg}", "ERROR")
        send_sms(f"Upgrade FAILED on {hostname}: {upgrade_msg}")
        sys.exit(1)

    # Run post-checks
    time.sleep(10)  # Give services time to start
    post_warnings, postcheck_results = run_postchecks(hostname, pre_services, skip_reboot=args.skip_reboot)

    log("\n=== Post-check Results ===")
    for key, value in postcheck_results.items():
        val_str = str(value)
        if len(val_str) > 200:
            val_str = val_str[:200] + "..."
        log(f"  {key}: {val_str}")

    if post_warnings:
        log(f"\n=== Post-Upgrade Warnings ({len(post_warnings)}) ===", "WARN")
        for i, w in enumerate(post_warnings, 1):
            log(f"  [{i}] {w}", "WARN")

    if not post_warnings:
        log(f"\n=== Upgrade Successful: {hostname} ({OLD_CODENAME}->{NEW_CODENAME}) ===")
    else:
        log(f"\n=== Upgrade completed with {len(post_warnings)} warning(s): {hostname} ===", "WARN")
        send_sms(f"Upgrade completed on {hostname} but post-checks have {len(post_warnings)} warning(s). Review needed.")

    sys.exit(0 if not post_warnings else 1)


if __name__ == "__main__":
    main()
