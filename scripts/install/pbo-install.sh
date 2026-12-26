#!/usr/bin/env bash
# Proxmox Backup Orchestrator - native install in a fresh Debian 13 LXC.
#
# Run as root INSIDE the container:
#   bash pbo-install.sh                  # latest stable GitHub release
#   bash pbo-install.sh --channel beta   # the previews too; PBO then stays on
#                                        # this channel (or PBO_CHANNEL=beta)
#   bash pbo-install.sh --ref main       # a branch or tag (web UI built locally)
#   bash pbo-install.sh --tarball x.tgz  # a local source archive (dev)
#   PBO_BACKUP_MODE=direct bash pbo-install.sh   # unattended: preselects the
#                                        # choice of the wizard (pbs | direct)
#
# Result: code in /opt/pbo, config in /etc/pbo (pbo.env 0600, tls/), local
# PostgreSQL (localhost only), service pbo.service = uvicorn HTTPS on :443 as
# user `pbo`, and the `update` command (pbo-update.sh).
#
# This file is also sourced by pbo-update.sh for its helper functions: nothing
# runs unless it is executed directly.
set -Eeuo pipefail
# Force a locale that always exists. SSH clients forward e.g. LANG=en_US.UTF-8,
# absent from a fresh container: PostgreSQL would then initialise its cluster
# in locale C / SQL_ASCII and psycopg would get bytes instead of str.
export LANG=C.UTF-8 LC_ALL=C.UTF-8

PBO_DEFAULT_REPO="Lucky12348/Backup-Orchestrator-for-Proxmox"
PBO_REPO="${PBO_REPO:-${PBO_DEFAULT_REPO}}"
PBO_DIR="${PBO_DIR:-/opt/pbo}"
PBO_ETC="${PBO_ETC:-/etc/pbo}"
PBO_ENV="${PBO_ETC}/pbo.env"
PBO_TLS="${PBO_ETC}/tls"
PBO_USER="pbo"
PBO_DB="pbo"
PBO_SYSTEMD_DIR="${PBO_SYSTEMD_DIR:-/etc/systemd/system}"
PBO_BIN_DIR="${PBO_BIN_DIR:-/usr/local/bin}"
# The port chosen at the installation is only written in the unit: `update` keeps it.
PBO_PORT="${PBO_PORT:-$(sed -n 's/^ExecStart=.* --port \([0-9]\{1,5\}\) .*/\1/p' "${PBO_SYSTEMD_DIR}/pbo.service" 2>/dev/null || true)}"
PBO_PORT="${PBO_PORT:-443}"
PBO_NODE_MAJOR="${PBO_NODE_MAJOR:-22}"
PBO_BACKUP_DIR="${PBO_BACKUP_DIR:-/var/backups/pbo}"
# Settings of root for the updates; `pbo` can read them, never write them.
PBO_UPDATE_CONF="${PBO_ETC}/update.conf"
# State and journal of the updates: written by root only, read by `pbo`.
PBO_UPDATE_DIR="${PBO_UPDATE_DIR:-/var/lib/pbo-update}"
# Data of PBO (StateDirectory of pbo.service). `pbo` controls it: root only ever
# deletes the update request there, by name.
PBO_DATA_DIR="${PBO_DATA_DIR:-/var/lib/pbo}"

PBO_REF=""
PBO_TARBALL=""
# stable | beta: which releases count, and the channel a new PBO starts on.
PBO_CHANNEL="${PBO_CHANNEL:-}"
# The options of this installation, to show the same command with another channel.
PBO_ARGS=()
PBO_SOURCE_VERSION=""
# Where the releases are read instead of GitHub (RELEASES_URL of update.conf).
PBO_RELEASES_URL="${PBO_RELEASES_URL:-}"
# Why the last pbo_die stopped, as a code for the web UI.
PBO_ERROR_CODE=""

pbo_info() { echo -e "\e[1;34m==>\e[0m $*"; }
pbo_ok() { echo -e "\e[1;32m ok\e[0m $*"; }
pbo_warn() { echo -e "\e[1;33mWARN\e[0m $*" >&2; }
pbo_die() {
  echo -e "\e[1;31mERROR\e[0m $*" >&2
  exit 1
}
# The same with a code, for the web UI (pbo-update.sh).
pbo_stop() {
  # shellcheck disable=SC2034
  PBO_ERROR_CODE="$1"
  shift
  pbo_die "$@"
}

pbo_require_root() {
  [[ ${EUID} -eq 0 ]] || pbo_die "run as root."
}

pbo_require_debian() {
  # shellcheck disable=SC1091
  . /etc/os-release
  [[ "${ID:-}" == "debian" ]] || pbo_die "Debian is required (found ${ID:-unknown})."
  if [[ "${VERSION_ID:-}" != "13" ]]; then
    pbo_warn "tested on Debian 13; found ${PRETTY_NAME:-unknown}."
  fi
}

pbo_install_packages() {
  pbo_info "Installing system packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends \
    ca-certificates curl git openssl xz-utils \
    python3 python3-venv \
    postgresql postgresql-client >/dev/null
  pbo_ok "packages installed"
}

# --- Sources -----------------------------------------------------------------------

# Settings of root: REPO=owner/name and RELEASES_URL=http(s)://…, one per line.
# Read, never executed.
pbo_read_update_conf() {
  local key value
  [[ -f "${PBO_UPDATE_CONF}" ]] || return 0
  if [[ "$(stat -c %u "${PBO_UPDATE_CONF}")" != "${EUID}" || -n "$(find "${PBO_UPDATE_CONF}" -perm /022)" ]]; then
    pbo_stop conf_unsafe "${PBO_UPDATE_CONF} must belong to root and be writable by root only."
  fi
  while IFS='=' read -r key value || [[ -n "${key}" ]]; do
    value="${value%$'\r'}"
    case "${key}" in
      REPO)
        [[ "${value}" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || pbo_die "REPO is not valid in ${PBO_UPDATE_CONF}"
        PBO_REPO="${value}"
        ;;
      RELEASES_URL)
        [[ -z "${value}" || "${value}" =~ ^https?://[A-Za-z0-9.:/_-]+$ ]] || pbo_die "RELEASES_URL is not valid in ${PBO_UPDATE_CONF}"
        PBO_RELEASES_URL="${value%/}"
        ;;
    esac
  done <"${PBO_UPDATE_CONF}"
}

pbo_write_update_conf() {
  local repo="# REPO=${PBO_DEFAULT_REPO}"
  [[ -f "${PBO_UPDATE_CONF}" ]] && return
  [[ "${PBO_REPO}" == "${PBO_DEFAULT_REPO}" ]] || repo="REPO=${PBO_REPO}"
  cat >"${PBO_UPDATE_CONF}" <<EOF
# Proxmox Backup Orchestrator - where the updates come from. For root only.
# The GitHub repository of the releases:
${repo}
# Another server instead of GitHub (tests): <url>/releases and
# <url>/download/<tag>/<file> must answer like GitHub.
# RELEASES_URL=
EOF
  chmod 0644 "${PBO_UPDATE_CONF}"
}

# List of the releases, as GitHub gives it.
pbo_releases_json() {
  local url="https://api.github.com/repos/${PBO_REPO}/releases?per_page=50"
  [[ -z "${PBO_RELEASES_URL}" ]] || url="${PBO_RELEASES_URL}/releases"
  curl -fsSL --connect-timeout 20 --max-time 60 "${url}"
}

pbo_asset_url() {
  local base="https://github.com/${PBO_REPO}/releases/download"
  [[ -z "${PBO_RELEASES_URL}" ]] || base="${PBO_RELEASES_URL}/download"
  echo "${base}/$1/pbo-${1#v}.tar.gz"
}

# The newest release of a channel, in a list on stdin: the choice of `update` and of
# PBO. This script is downloaded alone, before any code: it carries a copy of
# apps/api/app/core/versions.py (scripts/ci/test-install.sh compares both).
pbo_pick_release() {
  python3 -I -c "$(pbo_versions_py)" pick "$1"
}

pbo_versions_py() {
  cat <<'PBO_VERSIONS_PY'
"""Release versions, compared the same way by PBO and by `update`.

Standard library only: scripts/install/pbo-update.sh runs this file by itself
(`python3 -I versions.py pick stable < releases.json`).
scripts/install/pbo-install.sh carries an exact copy: change both.

"v1.0.0-beta.2" < "v1.0.0-beta.10" < "v1.0.0" (semver order). Anything else
("main@1a2b3c4", "local-…") is not a release: it has no order.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

CHANNELS = ("stable", "beta")
_RELEASE = re.compile(r"v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", re.ASCII)


def parse(version: str | None) -> tuple | None:
    """A key to sort releases with; None when it is not one."""
    match = _RELEASE.fullmatch((version or "").strip())
    if match is None:
        return None
    numbers = tuple(int(part) for part in match.groups()[:3])
    suffix = match.group(4)
    if suffix is None:
        return (*numbers, 1, ())  # after all its own previews
    parts = tuple((0, int(part), "") if part.isdecimal() else (1, 0, part) for part in suffix.split("."))
    return (*numbers, 0, parts)


def compare(left: str | None, right: str | None) -> int | None:
    """-1, 0 or 1; None when one of them has no order."""
    a, b = parse(left), parse(right)
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def is_preview(version: str | None) -> bool:
    key = parse(version)
    return key is not None and key[3] == 0


def is_major(installed: str | None, target: str | None) -> bool:
    """The first number changes. Unknown counts as major: never installed alone."""
    a, b = parse(installed), parse(target)
    return a is None or b is None or a[0] != b[0]


def pick(releases: Any, channel: str) -> dict[str, Any] | None:
    """The newest release of a channel, in a list as GitHub gives it. `beta` also
    takes the previews; a final version still wins over its own previews."""
    found = []
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        tag = release.get("tag_name")
        key = parse(tag) if isinstance(tag, str) else None
        if key is None or (channel != "beta" and (release.get("prerelease") or key[3] == 0)):
            continue
        found.append((key, release))
    return max(found, key=lambda item: item[0])[1] if found else None


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "pick":
        release = pick(json.load(sys.stdin), argv[1])
        if release is None:
            return 1
        print(release["tag_name"])
        return 0
    if len(argv) == 3 and argv[0] == "compare":
        order = compare(argv[1], argv[2])
        print("unknown" if order is None else order)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
PBO_VERSIONS_PY
}

pbo_latest_release() {
  local releases
  releases="$(pbo_releases_json)" || return 2
  pbo_pick_release "${PBO_CHANNEL:-stable}" <<<"${releases}"
}

# The command of this installation, with the channel of the previews.
pbo_beta_command() {
  local script="pbo-install.sh" mode=""
  [[ ! -f "$0" ]] || script="$0"
  [[ -z "${PBO_BACKUP_MODE:-}" ]] || mode="PBO_BACKUP_MODE=${PBO_BACKUP_MODE} "
  printf '%sbash %q' "${mode}" "${script}"
  ((${#PBO_ARGS[@]} == 0)) || printf ' %q' "${PBO_ARGS[@]}"
  printf ' --channel beta'  # last: it wins
}

pbo_no_release() {
  local preview
  if [[ "${PBO_CHANNEL:-stable}" == "stable" ]] && preview="$(PBO_CHANNEL=beta pbo_latest_release 2>/dev/null)"; then
    pbo_die "no stable release of ${PBO_REPO} yet, only a preview (${preview}). To install it:
  $(pbo_beta_command)"
  fi
  pbo_die "no GitHub release found for ${PBO_REPO}; use --ref <branch|tag>."
}

# Resolve PBO_REF (empty = latest release) into PBO_REF + PBO_RELEASE (1/0).
pbo_resolve_ref() {
  PBO_RELEASE=0
  if [[ -n "${PBO_TARBALL}" ]]; then
    return
  fi
  if [[ -z "${PBO_REF}" ]]; then
    local status=0
    PBO_REF="$(pbo_latest_release)" || status=$?
    case "${status}" in
      0) PBO_RELEASE=1 ;;
      2) pbo_die "the list of the releases of ${PBO_REPO} cannot be read: try again later, or use --ref <branch|tag>." ;;
      *) pbo_no_release ;;
    esac
  fi
}

# Fetch the sources into $1 (must not exist). Sets PBO_SOURCE_VERSION.
pbo_fetch_source() {
  local dest="$1" work asset sum status
  work="${dest}.download"
  rm -rf "${work}"
  mkdir -p "${dest}" "${work}"
  if [[ -n "${PBO_TARBALL}" ]]; then
    pbo_info "Extracting ${PBO_TARBALL}"
    tar -xzf "${PBO_TARBALL}" -C "${dest}" --strip-components=1 --no-same-owner
    PBO_SOURCE_VERSION="local-$(date +%Y%m%d%H%M%S)"
  else
    # A release tag provides a pre-built web UI (apps/web/dist) in its asset.
    asset="$(pbo_asset_url "${PBO_REF}")"
    status="$(curl -sSL --connect-timeout 20 -w '%{http_code}' -o "${work}/pbo.tar.gz" "${asset}")" || status="000"
    if [[ "${status}" == "200" ]]; then
      pbo_info "Release ${PBO_REF}"
      # No checksum, no installation.
      if ! curl -fsSL --connect-timeout 20 -o "${work}/pbo.tar.gz.sha256" "${asset}.sha256"; then
        pbo_stop checksum_missing "the checksum of ${PBO_REF} cannot be downloaded (${asset}.sha256): nothing was installed."
      fi
      sum="$(awk 'NR == 1 {print $1}' "${work}/pbo.tar.gz.sha256")"
      if [[ ! "${sum}" =~ ^[0-9a-f]{64}$ || "$(sha256sum <"${work}/pbo.tar.gz" | cut -d' ' -f1)" != "${sum}" ]]; then
        pbo_stop checksum_mismatch "the checksum of ${PBO_REF} does not match the downloaded file: nothing was installed."
      fi
      tar -xzf "${work}/pbo.tar.gz" -C "${dest}" --strip-components=1 --no-same-owner
      PBO_RELEASE=1
      PBO_SOURCE_VERSION="${PBO_REF}"
    else
      # Only a branch, or a tag without a release, is built from its sources.
      if [[ "${PBO_RELEASE:-0}" == "1" || "${status}" != "404" ]]; then
        pbo_stop download_failed "cannot download ${asset} (answer ${status})"
      fi
      pbo_info "Cloning ${PBO_REPO} @ ${PBO_REF} (not a release: the web UI is built here)"
      git clone --quiet --depth 1 --branch "${PBO_REF}" "https://github.com/${PBO_REPO}.git" "${dest}" ||
        pbo_die "cannot clone ref ${PBO_REF}"
      PBO_SOURCE_VERSION="${PBO_REF}@$(git -C "${dest}" rev-parse --short HEAD)"
      rm -rf "${dest}/.git"
    fi
  fi
  rm -rf "${work}"
  [[ -f "${dest}/apps/api/pyproject.toml" ]] || pbo_die "unexpected source layout in ${dest}"
  echo "${PBO_SOURCE_VERSION}" >"${dest}/VERSION"
}

# Build apps/web/dist with a temporary Node.js unless it is already there
# (release archives ship it pre-built). Node is removed afterwards.
pbo_build_web() {
  local src="$1" web arch node_dir base file
  web="${src}/apps/web"
  if [[ -f "${web}/dist/index.html" ]]; then
    pbo_ok "web UI already built"
    return
  fi
  case "$(uname -m)" in
    x86_64) arch="x64" ;;
    aarch64) arch="arm64" ;;
    *) pbo_die "unsupported architecture for Node.js: $(uname -m)" ;;
  esac
  node_dir="$(mktemp -d)"
  base="https://nodejs.org/dist/latest-v${PBO_NODE_MAJOR}.x"
  pbo_info "Building the web UI (temporary Node.js ${PBO_NODE_MAJOR})"
  curl -fsSL -o "${node_dir}/SHASUMS256.txt" "${base}/SHASUMS256.txt"
  file="$(awk -v suffix="linux-${arch}.tar.xz" '$2 ~ suffix"$" {print $2; exit}' "${node_dir}/SHASUMS256.txt")"
  [[ -n "${file}" ]] || pbo_die "Node.js archive not found in ${base}"
  curl -fsSL -o "${node_dir}/${file}" "${base}/${file}"
  (cd "${node_dir}" && grep " ${file}\$" SHASUMS256.txt | sha256sum -c --quiet -) || pbo_die "Node.js checksum mismatch"
  mkdir "${node_dir}/node"
  tar -xJf "${node_dir}/${file}" -C "${node_dir}/node" --strip-components=1
  (
    cd "${web}"
    export PATH="${node_dir}/node/bin:${PATH}" npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
    npm ci --loglevel=error >/dev/null
    npm run build --silent >/dev/null
  ) || pbo_die "web UI build failed"
  rm -rf "${web}/node_modules" "${node_dir}" /root/.npm
  pbo_ok "web UI built, Node.js removed"
}

# Python environment in $1/.venv (path must be the final one: venvs are not relocatable).
pbo_setup_venv() {
  local dir="$1"
  pbo_info "Creating the Python environment"
  rm -rf "${dir}/.venv"
  python3 -m venv "${dir}/.venv"
  "${dir}/.venv/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
  "${dir}/.venv/bin/pip" install --quiet --disable-pip-version-check -e "${dir}/apps/api"
  pbo_ok "Python environment ready"
}

# --- System configuration ---------------------------------------------------------------

pbo_create_user() {
  if ! id -u "${PBO_USER}" >/dev/null 2>&1; then
    useradd --system --home-dir "${PBO_DIR}" --no-create-home --shell /usr/sbin/nologin "${PBO_USER}"
  fi
}

# Always UTF8, whatever the cluster default (template0 accepts any encoding).
pbo_create_database() {
  runuser -u postgres -- createdb -O "${PBO_USER}" -E UTF8 --locale=C.UTF-8 -T template0 "${PBO_DB}"
}

pbo_database_encoding() {
  runuser -u postgres -- psql -tAc     "SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname='${PBO_DB}'" | tr -d '[:space:]'
}

# Create the database, or fix one left in SQL_ASCII by an earlier attempt:
# recreated if it holds no table, otherwise stop (data must be migrated by hand).
pbo_ensure_utf8_database() {
  local encoding tables
  encoding="$(pbo_database_encoding)"
  if [[ -z "${encoding}" ]]; then
    pbo_create_database
    return
  fi
  [[ "${encoding}" == "UTF8" ]] && return
  tables="$(runuser -u postgres -- psql -d "${PBO_DB}" -tAc     "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')" | tr -d '[:space:]')"
  if [[ "${tables}" == "0" ]]; then
    pbo_warn "database ${PBO_DB} is ${encoding} and empty: recreating it in UTF8"
    systemctl stop pbo.service 2>/dev/null || true
    runuser -u postgres -- dropdb "${PBO_DB}"
    pbo_create_database
    return
  fi
  pbo_die "database ${PBO_DB} is encoded ${encoding} and already holds ${tables} table(s); the app requires UTF8.
  Convert it by hand, e.g.:
    systemctl stop pbo
    runuser -u postgres -- pg_dump -Fc ${PBO_DB} > /root/pbo.dump
    runuser -u postgres -- dropdb ${PBO_DB}
    runuser -u postgres -- createdb -O ${PBO_USER} -E UTF8 --locale=C.UTF-8 -T template0 ${PBO_DB}
    runuser -u postgres -- pg_restore -d ${PBO_DB} --no-owner --role ${PBO_USER} /root/pbo.dump
  (only safe if the stored text is plain ASCII / valid UTF-8), then re-run this script."
}

pbo_setup_postgres() {
  local conf password
  pbo_info "Configuring PostgreSQL (localhost only)"
  conf="$(find /etc/postgresql -name postgresql.conf -path '*/main/*' | sort -V | tail -n1)"
  [[ -n "${conf}" ]] || pbo_die "postgresql.conf not found"
  if grep -qE "^\s*listen_addresses" "${conf}"; then
    sed -i -E "s/^\s*listen_addresses\s*=.*/listen_addresses = 'localhost'/" "${conf}"
  else
    echo "listen_addresses = 'localhost'" >>"${conf}"
  fi
  systemctl enable --quiet postgresql
  systemctl restart postgresql

  if [[ -f "${PBO_ENV}" ]] && grep -q '^DATABASE_URL=' "${PBO_ENV}"; then
    pbo_ensure_utf8_database
    pbo_ok "database already configured (credentials kept)"
    return
  fi
  password="$(openssl rand -hex 24)"
  if grep -q 1 <<<"$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='${PBO_USER}'")"; then
    runuser -u postgres -- psql -q -c "ALTER ROLE ${PBO_USER} WITH LOGIN PASSWORD '${password}'"
  else
    runuser -u postgres -- psql -q -c "CREATE ROLE ${PBO_USER} WITH LOGIN PASSWORD '${password}'"
  fi
  pbo_ensure_utf8_database
  PBO_NEW_DATABASE_URL="postgresql+psycopg://${PBO_USER}:${password}@127.0.0.1:5432/${PBO_DB}"
  pbo_ok "database ${PBO_DB} ready"
}

# Preselects the backup mode in the setup wizard, nothing more.
pbo_check_backup_mode() {
  case "${PBO_BACKUP_MODE:-}" in
  "" | pbs | direct) ;;
  *) pbo_die "PBO_BACKUP_MODE must be pbs or direct (found '${PBO_BACKUP_MODE}')." ;;
  esac
}

pbo_check_channel() {
  case "${PBO_CHANNEL}" in
  "" | stable | beta) ;;
  *) pbo_die "the channel must be stable or beta (found '${PBO_CHANNEL}')." ;;
  esac
}

pbo_write_env() {
  install -d -m 0755 "${PBO_ETC}"
  if [[ -f "${PBO_ENV}" ]]; then
    pbo_ok "${PBO_ENV} kept (AUTH_SECRET_KEY must never change: it encrypts stored secrets)"
    [[ -z "${PBO_CHANNEL}" ]] || pbo_warn "the channel of an installation already in use is not changed: Settings > Updates."
    return
  fi
  pbo_info "Writing ${PBO_ENV}"
  umask 077
  cat >"${PBO_ENV}" <<EOF
# Proxmox Backup Orchestrator - generated by pbo-install.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ).
# Bootstrap values only: everything else is configured in the web UI.
# AUTH_SECRET_KEY signs sessions AND encrypts the secrets stored in the
# database: changing it logs everyone out and makes those secrets unreadable.
APP_ENV=production
AUTH_SECRET_KEY=$(openssl rand -hex 32)
DATABASE_URL=${PBO_NEW_DATABASE_URL}
AUTH_COOKIE_SECURE=true
WEB_DIST_DIR=${PBO_DIR}/apps/web/dist
PBO_AGENT_SOURCE_DIR=${PBO_DIR}/apps/agent
PBO_TLS_CERT_FILE=${PBO_TLS}/cert.pem
${PBO_BACKUP_MODE:+PBO_BACKUP_MODE=${PBO_BACKUP_MODE}}
${PBO_CHANNEL:+PBO_CHANNEL=${PBO_CHANNEL}}
EOF
  chmod 0600 "${PBO_ENV}"
  umask 022
}

pbo_primary_ip() {
  hostname -I 2>/dev/null | awk '{print $1}'
}

pbo_create_certificate() {
  local ip
  install -d -m 0750 -o root -g "${PBO_USER}" "${PBO_TLS}"
  if [[ -f "${PBO_TLS}/cert.pem" && -f "${PBO_TLS}/key.pem" ]]; then
    pbo_ok "TLS certificate kept"
  else
    pbo_info "Generating a self-signed TLS certificate"
    ip="$(pbo_primary_ip)"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
      -subj "/CN=$(hostname -s)" \
      -addext "subjectAltName=DNS:$(hostname -s),DNS:localhost${ip:+,IP:${ip}},IP:127.0.0.1" \
      -keyout "${PBO_TLS}/key.pem" -out "${PBO_TLS}/cert.pem" >/dev/null 2>&1
  fi
  chown root:"${PBO_USER}" "${PBO_TLS}/key.pem" "${PBO_TLS}/cert.pem"
  chmod 0640 "${PBO_TLS}/key.pem"
  chmod 0644 "${PBO_TLS}/cert.pem"
}

pbo_cert_fingerprint() {
  openssl x509 -in "${PBO_TLS}/cert.pem" -noout -fingerprint -sha256 | cut -d= -f2
}

pbo_write_service() {
  cat >"${PBO_SYSTEMD_DIR}/pbo.service" <<EOF
[Unit]
Description=Proxmox Backup Orchestrator (web UI + API)
Wants=network-online.target
After=network-online.target postgresql.service
Requires=postgresql.service
# Set while an update replaces the code and the database: after a power cut PBO
# waits for pbo-update-recover.service instead of starting half updated.
ConditionPathExists=!${PBO_UPDATE_DIR}/hold

[Service]
Type=simple
User=${PBO_USER}
Group=${PBO_USER}
WorkingDirectory=${PBO_DIR}/apps/api
EnvironmentFile=${PBO_ENV}
# Writable data (disk photos, Phase 5f): /var/lib/pbo, also under ProtectSystem=strict.
StateDirectory=pbo
StateDirectoryMode=0750
Environment=PYTHONDONTWRITEBYTECODE=1
# Clear message (no traceback) when the database is not UTF8.
ExecStartPre=${PBO_DIR}/.venv/bin/python -m app.db.preflight
ExecStart=${PBO_DIR}/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port ${PBO_PORT} --ssl-certfile ${PBO_TLS}/cert.pem --ssl-keyfile ${PBO_TLS}/key.pem --no-server-header --timeout-graceful-shutdown 5
Restart=on-failure
RestartSec=5
# An open browser tab keeps /api/v1/events open: uvicorn waits 5 s for it, then
# the app stops its own tasks. systemd kills what is left after 20 s.
TimeoutStopSec=20

# Port 443 without root.
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
# Hardening (needs the LXC "nesting" feature, on by default for community-scripts).
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictNamespaces=yes
RestrictRealtime=yes
LockPersonality=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
SystemCallArchitectures=native
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
}

# `pbo-update`, and what lets the web UI ask for it (docs/SECURITY.md). Also
# called by the `update` of older versions: this is how they get the units.
pbo_install_update_command() {
  install -m 0755 "${PBO_DIR}/scripts/install/pbo-update.sh" "${PBO_BIN_DIR}/pbo-update"
  # community-scripts convention: `update` inside the container. Theirs is a file
  # of its own (scripts/community): it is kept.
  if [[ "${PBO_UPDATE_LINK:-1}" == "1" && (-L /usr/bin/update || ! -e /usr/bin/update) ]]; then
    ln -sf "${PBO_BIN_DIR}/pbo-update" /usr/bin/update
  fi
  pbo_write_update_conf
  pbo_write_update_units
}

pbo_prepare_update_dir() {
  install -d -m 0750 -o root -g "${PBO_USER}" "${PBO_UPDATE_DIR}"
}

# `pbo` asks by creating ONE file in its own directory; root reads nothing in it.
pbo_write_update_units() {
  pbo_prepare_update_dir
  cat >"${PBO_SYSTEMD_DIR}/pbo-update.path" <<EOF
[Unit]
Description=Update asked from the web UI of Proxmox Backup Orchestrator

[Path]
PathExists=${PBO_DATA_DIR}/update-request

[Install]
WantedBy=multi-user.target
EOF
  cat >"${PBO_SYSTEMD_DIR}/pbo-update.service" <<EOF
[Unit]
Description=Proxmox Backup Orchestrator: install the latest release
Wants=network-online.target
After=network-online.target postgresql.service
# Killed before it could put the previous version back.
OnFailure=pbo-update-recover.service

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=${PBO_BIN_DIR}/pbo-update --requested
# Stopped in the middle (container shutdown): time to put the previous version back.
TimeoutStopSec=15min
EOF
  cat >"${PBO_SYSTEMD_DIR}/pbo-update-recover.service" <<EOF
[Unit]
Description=Proxmox Backup Orchestrator: finish an interrupted update
Wants=network-online.target
After=network-online.target postgresql.service pbo.service
ConditionPathExists=${PBO_UPDATE_DIR}/state

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=${PBO_BIN_DIR}/pbo-update --recover
TimeoutStopSec=15min

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --quiet pbo-update-recover.service
  systemctl enable --quiet --now pbo-update.path
}

pbo_wait_healthy() {
  local timeout="${1:-90}" i
  for ((i = 0; i < timeout; i += 2)); do
    if curl -fsk --max-time 3 "https://127.0.0.1:${PBO_PORT}/health" >/dev/null 2>&1; then
      return 0
    fi
    if [[ "$(systemctl show -p ExecMainStatus --value pbo.service)" == "226" ]]; then
      pbo_warn "systemd sandboxing failed (226/NAMESPACE): enable 'nesting' on the LXC (pct set <id> --features nesting=1)."
      return 1
    fi
    sleep 2
  done
  return 1
}

pbo_parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --channel) PBO_CHANNEL="${2:-none}"; shift 2 || shift ;;
      --ref) PBO_REF="${2:-}"; shift 2 ;;
      --tarball) PBO_TARBALL="$(readlink -f "${2:-}")"; shift 2 ;;
      --repo) PBO_REPO="${2:-}"; shift 2 ;;
      --port) PBO_PORT="${2:-}"; shift 2 ;;
      -h | --help)
        sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
      *) pbo_die "unknown option: $1 (see --help)" ;;
    esac
  done
}

pbo_install_main() {
  PBO_ARGS=("$@")
  pbo_parse_args "$@"
  pbo_require_root
  pbo_require_debian
  pbo_check_backup_mode
  pbo_check_channel
  if [[ -f "${PBO_DIR}/VERSION" ]]; then
    if curl -fsk --max-time 3 "https://127.0.0.1:${PBO_PORT}/health" >/dev/null 2>&1; then
      pbo_die "already installed and running (${PBO_DIR}): use 'update'."
    fi
    pbo_warn "previous install found but not running: installing again (${PBO_ENV} and the database are kept)."
    systemctl stop pbo.service 2>/dev/null || true
  fi
  pbo_install_packages
  pbo_resolve_ref
  rm -rf "${PBO_DIR}"
  pbo_fetch_source "${PBO_DIR}"
  pbo_build_web "${PBO_DIR}"
  pbo_create_user
  pbo_setup_venv "${PBO_DIR}"
  chown -R root:root "${PBO_DIR}"
  chmod -R go-w "${PBO_DIR}"
  pbo_setup_postgres
  pbo_write_env
  pbo_create_certificate
  pbo_write_service
  pbo_install_update_command
  install -d -m 0700 "${PBO_BACKUP_DIR}"

  pbo_info "Starting pbo.service"
  systemctl enable --quiet pbo.service
  systemctl restart pbo.service
  pbo_wait_healthy 120 || pbo_die "the app did not become healthy: journalctl -u pbo.service -n 80"

  local ip
  ip="$(pbo_primary_ip)"
  echo
  pbo_ok "Proxmox Backup Orchestrator $(cat "${PBO_DIR}/VERSION") is running."
  echo
  echo "  Open https://${ip:-<container-ip>} to start the setup wizard."
  echo "  (self-signed certificate; SHA-256 fingerprint:"
  echo "   $(pbo_cert_fingerprint))"
  echo
  echo "  Update later with:  update"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  pbo_install_main "$@"
fi
