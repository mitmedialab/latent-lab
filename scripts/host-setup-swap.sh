#!/usr/bin/env bash
# Persistent swap for a Docker Compose host (run once, as root, ON THE HOST).
#
# Why: the processing-server's compose memory limit (mem_limit +
# memswap_limit, see docker-compose.base.yaml) only spills a large ingest to
# swap if the host HAS swap. Without it the cgroup limit just OOM-kills the
# job sooner — safe for the host, but a 100k+ row dataset never finishes.
#
# Usage:  sudo scripts/host-setup-swap.sh [SIZE] [PATH]
#         defaults: SIZE=32G  PATH=/swapfile
# Idempotent: an active swapfile at PATH is left as is; the fstab entry and
# sysctl drop-in are (re)written only when missing.
#
# Azure VMs: do NOT put the swapfile on the ephemeral resource disk
# (/mnt, /dev/sdb1) with a plain fstab entry — it is wiped on deallocate and
# the missing file stalls boot. Use the OS disk (the default here) or
# cloud-init/waagent's ResourceDisk.EnableSwap.
set -euo pipefail

SIZE="${1:-32G}"
SWAPFILE="${2:-/swapfile}"

if [[ $EUID -ne 0 ]]; then
  echo "run as root (sudo $0 $*)" >&2
  exit 1
fi

if swapon --show=NAME --noheadings | grep -qx "$SWAPFILE"; then
  echo "$SWAPFILE already active"
else
  if [[ ! -f "$SWAPFILE" ]]; then
    echo "allocating $SIZE at $SWAPFILE"
    # fallocate is instant; some filesystems (btrfs w/o nocow, some XFS)
    # refuse fallocated swap — fall back to dd.
    fallocate -l "$SIZE" "$SWAPFILE" || {
      rm -f "$SWAPFILE"
      dd if=/dev/zero of="$SWAPFILE" bs=1M count="$(numfmt --from=iec "$SIZE" | awk '{print int($1/1048576)}')" status=progress
    }
    chmod 600 "$SWAPFILE"
    mkswap "$SWAPFILE"
  fi
  chmod 600 "$SWAPFILE"
  swapon "$SWAPFILE"
fi

if ! grep -qE "^[[:space:]]*${SWAPFILE}[[:space:]]" /etc/fstab; then
  echo "$SWAPFILE none swap sw 0 0" >> /etc/fstab
  echo "added $SWAPFILE to /etc/fstab"
fi

# Prefer dropping page cache over swapping out the DB / app server; the
# processing job still spills once it hits its cgroup RAM limit.
SYSCTL=/etc/sysctl.d/99-latentlab-swap.conf
if [[ ! -f "$SYSCTL" ]]; then
  echo "vm.swappiness=10" > "$SYSCTL"
  sysctl -p "$SYSCTL"
fi

swapon --show
free -h
