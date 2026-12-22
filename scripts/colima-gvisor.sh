#!/usr/bin/env bash
# Install gVisor (runsc) into a Colima VM and register it with Docker, persistently.
#
#   scripts/colima-gvisor.sh install   # idempotent
#   scripts/colima-gvisor.sh status
#   scripts/colima-gvisor.sh revert
#
# What install does:
#   1. Downloads the pinned gVisor release for the VM's architecture on the host and
#      verifies its SHA-512 against the published checksum.
#   2. Copies runsc, containerd-shim-runsc-v1 and gvisor-bin/ into /usr/local/bin in
#      the VM, and checks the copied files' SHA-512 against the verified ones.
#   3. Adds two Docker runtimes to colima.yaml (`docker.runtimes`), because Colima
#      rewrites /etc/docker/daemon.json from that key on every start:
#        runsc      code candidates and test runs
#        runsc-uds  long-lived RPC workers (--host-uds=create, for a Unix socket on a volume)
#   4. Registers the same runtimes in the running VM and reloads dockerd with SIGHUP,
#      so running containers are not restarted and no `colima restart` is needed.
#   5. Runs a hardened smoke test under runsc.
#
# The binaries live on the VM disk: they survive `colima stop` and `colima start`,
# not `colima delete`. Run install again after recreating the VM.
#
# Environment: COLIMA_PROFILE (default "default"), GVISOR_RELEASE (default below),
# COLIMA_CONFIG (path to colima.yaml; default from COLIMA_HOME and the profile).
# Needs: colima, docker, curl, shasum, tar with zstd support (macOS bsdtar), uv.
set -euo pipefail

RELEASE="${GVISOR_RELEASE:-20260921.0}"
PROFILE="${COLIMA_PROFILE:-default}"
CONFIG="${COLIMA_CONFIG:-${COLIMA_HOME:-$HOME/.colima}/${PROFILE}/colima.yaml}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET="https://storage.googleapis.com/gvisor/releases/release"
SMOKE_IMAGE="python:3.12-slim@sha256:05cda9777409a9c3ffddd94a4c476b79f0769a0b4857f0c7ed9226b6800b0d6f"
FILES=(runsc containerd-shim-runsc-v1 gvisor-bin)

vm() { colima ssh --profile "$PROFILE" -- "$@"; }
log() { printf '==> %s\n' "$*"; }

require_running() {
  colima status --profile "$PROFILE" >/dev/null 2>&1 || { echo "Colima profile '$PROFILE' is not running" >&2; exit 1; }
}

installed_version() { vm bash -c '/usr/local/bin/runsc --version 2>/dev/null | head -1' || true; }

reload_docker() {
  local before after
  before="$(vm systemctl show docker -p MainPID --value)"
  vm sudo systemctl reload docker
  sleep 2
  after="$(vm systemctl show docker -p MainPID --value)"
  [[ "$before" == "$after" ]] || { echo "dockerd restarted (pid $before -> $after); expected a reload" >&2; exit 1; }
  log "dockerd reloaded (pid $after unchanged)"
}

register_live() {
  # Sidecars were installed and verified above, so runsc must not fetch its own.
  local strict=(--download-sidecars=NEVER --require-sidecars=ALWAYS)
  vm sudo /usr/local/bin/runsc install "${strict[@]}" --runtime=runsc
  vm sudo /usr/local/bin/runsc install "${strict[@]}" --runtime=runsc-uds -- --host-uds=create
  reload_docker
}

install_binaries() {
  local arch work
  arch="$(vm uname -m)"
  if [[ "$(installed_version)" == "runsc version release-${RELEASE}" ]]; then
    log "runsc release-${RELEASE} already installed in the VM"
    return
  fi
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' RETURN
  log "downloading gVisor ${RELEASE} (${arch})"
  (cd "$work" &&
    curl -sSfLO "${BUCKET}/${RELEASE}/${arch}/gvisor.tar.zstd" &&
    curl -sSfLO "${BUCKET}/${RELEASE}/${arch}/gvisor.tar.zstd.sha512" &&
    shasum -a 512 -c gvisor.tar.zstd.sha512 &&
    mkdir x && tar -xf gvisor.tar.zstd -C x)
  log "copying binaries into the VM"
  COPYFILE_DISABLE=1 tar --no-xattrs --uid 0 --gid 0 -C "$work/x" -cf - "${FILES[@]}" |
    vm sudo tar --no-same-permissions -xf - -C /usr/local/bin
  diff <(cd "$work/x" && shasum -a 512 runsc containerd-shim-runsc-v1 gvisor-bin/* | awk '{print $1}' | sort) \
       <(vm bash -c 'cd /usr/local/bin && sha512sum runsc containerd-shim-runsc-v1 gvisor-bin/*' | awk '{print $1}' | sort) ||
    { echo "checksum mismatch after copy" >&2; exit 1; }
  log "checksums match: $(installed_version)"
}

smoke_test() {
  docker run --rm --runtime=runsc --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --memory 256m --user 65534:65534 \
    "$SMOKE_IMAGE" python -c 'import os; print("gVisor kernel:", os.uname().release)'
}

cmd_install() {
  require_running
  install_binaries
  log "persisting runtimes in $(basename "$CONFIG")"
  uv run -q "$HERE/colima_config.py" apply "$CONFIG"
  register_live
  smoke_test
}

cmd_status() {
  require_running
  echo "installed: $(installed_version)"
  echo "docker runtimes: $(docker info --format '{{range $k, $v := .Runtimes}}{{$k}} {{end}}')"
  grep -q 'habitat-gvisor: begin' "$CONFIG" && echo "colima.yaml: runtimes persisted" || echo "colima.yaml: runtimes not persisted"
}

cmd_revert() {
  require_running
  uv run -q "$HERE/colima_config.py" revert "$CONFIG"
  vm sudo /usr/local/bin/runsc uninstall --runtime=runsc-uds 2>/dev/null || true
  vm sudo /usr/local/bin/runsc uninstall --runtime=runsc 2>/dev/null || true
  reload_docker
  vm sudo rm -rf /usr/local/bin/runsc /usr/local/bin/containerd-shim-runsc-v1 /usr/local/bin/gvisor-bin
  log "gVisor removed; runtimes: $(docker info --format '{{range $k, $v := .Runtimes}}{{$k}} {{end}}')"
}

case "${1:-}" in
  install) cmd_install ;;
  status) cmd_status ;;
  revert) cmd_revert ;;
  *) echo "usage: $0 install|status|revert" >&2; exit 2 ;;
esac
