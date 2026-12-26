#!/usr/bin/env bash
# Proxmox Backup Orchestrator - update, installed as `update` (and `pbo-update`).
#
#   update                    # latest release of the channel chosen in PBO
#   update --ref v1.2.0       # a given tag (or a branch: the web UI is built here)
#   update --tarball x.tgz    # a local source archive (dev)
#   update --force            # reinstall even if already on that version
#   update --allow-downgrade  # accept an older version (the database may not follow)
#   update --even-if-busy     # do not wait for a running backup: it is cut
#   update --recover          # only finish or undo an interrupted update
#
# Steps: checks (room, running operations) -> fetch the new version into
# /opt/pbo.new -> PBO starts nothing new -> stop -> database backup -> swap the
# directories -> Python env -> migrations -> start -> /health.
# Any failure from the stop on restores the previous code AND database, once. The
# step under way is written in /var/lib/pbo-update/state: after a power cut, the
# next `update` (or the next boot) first puts things back in order.
set -Eeuo pipefail
# See pbo-install.sh: a locale missing from the container breaks PostgreSQL tools.
export LANG=C.UTF-8 LC_ALL=C.UTF-8

PBO_DIR="${PBO_DIR:-/opt/pbo}"
STAGE_DIR="${PBO_DIR}.new"
PREVIOUS_DIR="${PBO_DIR}.previous"
FAILED_DIR="${PBO_DIR}.failed"

INSTALL_LIB="${PBO_INSTALL_LIB:-${PBO_DIR}/scripts/install/pbo-install.sh}"
# Cut between the two moves of the swap: only the previous version is there.
[[ -f "${INSTALL_LIB}" ]] || INSTALL_LIB="${PREVIOUS_DIR}/scripts/install/pbo-install.sh"
[[ -f "${INSTALL_LIB}" ]] || {
  echo "ERROR: ${PBO_DIR} not found: is Proxmox Backup Orchestrator installed?" >&2
  exit 1
}
# shellcheck source=pbo-install.sh
source "${INSTALL_LIB}"

FORCE=0
REQUESTED=0
RECOVER_ONLY=0
ALLOW_DOWNGRADE=0
EVEN_IF_BUSY=0
REPO_GIVEN=""
KEEP_BACKUPS=5
MARGIN_KB=$((300 * 1024))

STATE_FILE="${PBO_UPDATE_DIR}/state"
STATUS_FILE="${PBO_UPDATE_DIR}/status.json"
HOLD_FILE="${PBO_UPDATE_DIR}/hold"
LOG_FILE="${PBO_UPDATE_DIR}/update.log"
RESTORE_DB_NAME="${PBO_DB}_restore"
REPLACED_DB_NAME="${PBO_DB}_replaced"

STEP="check"
FROM=""
TO=""
BACKUP_FILE=""
STARTED_AT=""
FAIL_COMMAND=""
FAIL_MESSAGE=""
# 1 from the stop of the service to /health: a failure puts the previous version back.
CRITICAL=0
# 1 while the status file says "running" for this process.
WAITING_RESULT=0
TEE_PID=""

pbo_update_parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --ref) PBO_REF="${2:-}"; shift 2 ;;
      --tarball) PBO_TARBALL="$(readlink -f "${2:-}")"; shift 2 ;;
      --repo) REPO_GIVEN="${2:-}"; shift 2 ;;
      --force) FORCE=1; shift ;;
      --allow-downgrade) ALLOW_DOWNGRADE=1; shift ;;
      --even-if-busy) EVEN_IF_BUSY=1; shift ;;
      --recover) RECOVER_ONLY=1; shift ;;
      # From pbo-update.service only: always the latest release, no option.
      --requested) REQUESTED=1; shift ;;
      -h | --help)
        sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
      *) pbo_die "unknown option: $1 (see --help)" ;;
    esac
  done
}

# The same as in pbo-install.sh, and the reason is kept for PBO.
pbo_die() {
  FAIL_MESSAGE="$*"
  echo -e "\e[1;31mERROR\e[0m $*" >&2
  exit 1
}

# --- State, status and journal ----------------------------------------------------------
# All in a directory of root. Files are replaced in one move: never half written.

pbo_replace_file() { # path mode group, content on stdin
  local tmp="$1.tmp"
  (umask 077 && cat >"${tmp}")
  chown "root:$3" "${tmp}"
  chmod "$2" "${tmp}"
  sync "${tmp}"
  mv -fT "${tmp}" "$1"
}

# What a new `update` needs to finish or undo this one.
pbo_write_state() {
  STEP="$1"
  printf 'STEP=%s\nFROM=%s\nTO=%s\nBACKUP_FILE=%s\nSTARTED_AT=%s\n' \
    "${STEP}" "${FROM}" "${TO}" "${BACKUP_FILE}" "${STARTED_AT}" |
    pbo_replace_file "${STATE_FILE}" 0600 root
  sync
  pbo_write_status running
}

pbo_read_state() {
  local key value
  while IFS='=' read -r key value; do
    case "${key}" in
      STEP) STEP="${value}" ;;
      FROM) FROM="${value}" ;;
      TO) TO="${value}" ;;
      BACKUP_FILE) BACKUP_FILE="${value}" ;;
      STARTED_AT) STARTED_AT="${value}" ;;
    esac
  done <"${STATE_FILE}"
}

pbo_json_text() {
  local text="${1//[$'\x01'-$'\x1f']/ }"
  text="${text//\\/\\\\}"
  printf '"%s"' "${text//\"/\\\"}"
}

# Read by PBO (app/services/app_updates.py). state: running | success |
# up_to_date | failed (nothing was changed) | rolled_back | rollback_failed.
pbo_write_status() {
  local state="$1" code="${2:-}" message="${3:-}" now start=0 finished=""
  now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  [[ "${state}" == "running" ]] || finished="${now}"
  # Tells this process from a later one with the same number.
  if [[ -r "/proc/$$/stat" ]]; then
    start="$(sed 's/^.*) //' "/proc/$$/stat" | cut -d' ' -f20)"
  fi
  {
    printf '{"state": "%s", "step": "%s", "from": ' "${state}" "${STEP}"
    pbo_json_text "${FROM}"
    printf ', "to": '
    pbo_json_text "${TO}"
    printf ', "code": "%s", "message": ' "${code}"
    pbo_json_text "${message:0:500}"
    printf ', "started_at": "%s", "updated_at": "%s", "finished_at": "%s", "pid": %s, "pid_start": "%s"}\n' \
      "${STARTED_AT}" "${now}" "${finished}" "$$" "${start}"
  } | pbo_replace_file "${STATUS_FILE}" 0640 "${PBO_USER}"
}

# Everything also goes to the journal, which PBO shows. `tee` outlives a stop of
# the service or a closed terminal: the rollback still has somewhere to write.
pbo_start_journal() {
  if [[ -f "${LOG_FILE}" ]]; then
    mv -fT "${LOG_FILE}" "${LOG_FILE}.1"
  fi
  install -m 0640 -o root -g "${PBO_USER}" /dev/null "${LOG_FILE}"
  exec 8>&1 9>&2
  exec > >(
    trap '' INT TERM HUP PIPE
    exec tee -a "${LOG_FILE}"
  ) 2>&1
  TEE_PID=$!
}

pbo_stop_journal() {
  [[ -n "${TEE_PID}" ]] || return 0
  exec 1>&8 2>&9 8>&- 9>&-
  wait "${TEE_PID}" 2>/dev/null || true
  TEE_PID=""
}

pbo_clear_stage() {
  rm -rf "${STAGE_DIR:?}" "${STAGE_DIR:?}.download"
}

# --- Checks --------------------------------------------------------------------------------

# Deletes the request of the web UI, whatever it is: a link is removed, never
# followed, and nothing in it is read.
pbo_take_request() {
  rm -rf --one-file-system -- "${PBO_DATA_DIR:?}/update-request"
}

pbo_lock() {
  exec 7>"${PBO_UPDATE_DIR}/lock"
  chmod 0600 "${PBO_UPDATE_DIR}/lock"
  flock --nonblock --exclusive 7 || pbo_die "another update is already running (journal: ${LOG_FILE})."
}

pbo_versions() {
  python3 -I "$(dirname "${INSTALL_LIB}")/../../apps/api/app/core/versions.py" "$@"
}

# The only thing read from the database: anything but "beta" means "stable".
pbo_channel() {
  local channel
  channel="$(runuser -u postgres -- psql -d "${PBO_DB}" -tAc "SELECT value FROM app_settings WHERE key = 'UPDATE_CHANNEL'" 2>/dev/null || true)"
  if [[ "${channel//[[:space:]]/}" == "beta" ]]; then echo beta; else echo stable; fi
}

# The version to install, in PBO_REF (nothing for --tarball).
pbo_choose_version() {
  local channel releases order
  PBO_RELEASE=0
  if [[ -n "${PBO_TARBALL}" ]]; then
    TO="local"
    return
  fi
  if [[ -z "${PBO_REF}" ]]; then
    channel="$(pbo_channel)"
    releases="$(pbo_releases_json)" || pbo_stop releases_unreachable "the list of the releases cannot be read."
    PBO_REF="$(pbo_versions pick "${channel}" <<<"${releases}")" ||
      pbo_stop no_release "no release found for ${PBO_REPO} (channel ${channel}); use --ref <branch|tag>."
    PBO_RELEASE=1 # pbo_fetch_source: a release is never replaced by its sources
  fi
  [[ "${PBO_REF}" =~ ^[A-Za-z0-9._/+-]+$ ]] || pbo_die "invalid version: ${PBO_REF}"
  TO="${PBO_REF}"
  order="$(pbo_versions compare "${TO}" "${FROM}")"
  if [[ "${order}" == "-1" ]] && ((!ALLOW_DOWNGRADE)); then
    pbo_stop downgrade "${TO} is older than ${FROM}: its database cannot go back. Use --allow-downgrade to accept it."
  fi
}

pbo_database_kb() {
  local bytes
  bytes="$(runuser -u postgres -- psql -tAc "SELECT pg_database_size('${PBO_DB}')" | tr -d '[:space:]')"
  echo $((${bytes:-0} / 1024 + 1))
}

# Room for the new version beside the old one, the database backup, and the
# second database a rollback needs. Each file system is counted once.
pbo_check_room() {
  local code_kb db_kb cluster path need mount free line total
  local -A needs=()
  code_kb="$(du -sk "${PBO_DIR}" | cut -f1)"
  # Built here: Node.js and the packages of the web UI, removed afterwards.
  ((PBO_RELEASE)) || code_kb=$((code_kb + 1024 * 1024))
  db_kb="$(pbo_database_kb)"
  cluster="$(runuser -u postgres -- psql -tAc "SHOW data_directory" | tr -d '[:space:]')"
  install -d -m 0700 "${PBO_BACKUP_DIR}"
  while read -r need path; do
    line="$(df -Pk "${path}" | tail -n1)"
    mount="${line##* }"
    free="$(awk '{print $4}' <<<"${line}")"
    total=$((${needs[${mount}]:-${MARGIN_KB}} + need))
    needs[${mount}]="${total}"
    if ((free < total)); then
      pbo_stop no_space "not enough room on ${mount}: $((total / 1024)) MiB needed, $((free / 1024)) MiB free. Nothing was changed."
    fi
  done <<EOF
${code_kb} $(dirname "${PBO_DIR}")
${db_kb} ${PBO_BACKUP_DIR}
${db_kb} ${cluster:-/}
EOF
}

# PBO itself says what runs (app/update_cli.py): `check` only looks, `close` also
# stops it from starting anything new, in one transaction.
pbo_operations() {
  local status=0
  if [[ -f "${PBO_DIR}/apps/api/app/update_cli.py" ]]; then
    (
      set -a
      # shellcheck disable=SC1090
      . "${PBO_ENV}"
      set +a
      cd "${PBO_DIR}/apps/api"
      PYTHONDONTWRITEBYTECODE=1 runuser -u "${PBO_USER}" -- "${PBO_DIR}/.venv/bin/python" -m app.update_cli "$@"
    ) || status=$?
  else
    status=4
  fi
  ((status != 0)) || return 0
  if ! systemctl is-active --quiet pbo.service; then
    pbo_warn "PBO is not running: nothing to interrupt."
    return
  fi
  if ((EVEN_IF_BUSY)); then
    pbo_warn "--even-if-busy: the update does not wait."
    return
  fi
  if ((status == 3)); then
    pbo_stop busy "an operation is running (see above): try again when it is over. Nothing was changed."
  fi
  pbo_stop busy_unknown "PBO cannot say whether a backup is running: nothing was changed. --even-if-busy updates anyway."
}

# The migrations never go back: the new code must know the present schema.
pbo_check_schema() {
  local revision
  revision="$(runuser -u postgres -- psql -d "${PBO_DB}" -tAc "SELECT version_num FROM alembic_version" 2>/dev/null | tr -d '[:space:]' || true)"
  if [[ -z "${revision}" ]] || ((ALLOW_DOWNGRADE)); then
    return 0
  fi
  if ! grep -rqsF "\"${revision}\"" "${STAGE_DIR}/apps/api/app/db/migrations/versions"; then
    pbo_stop downgrade "this version is older than the database (${revision}). Use --allow-downgrade to accept it."
  fi
}

# --- Database ------------------------------------------------------------------------------

pbo_backup_database() {
  local version="${FROM//[^A-Za-z0-9._-]/_}" partial="${PBO_BACKUP_DIR}/pbo.partial"
  install -d -m 0700 "${PBO_BACKUP_DIR}"
  BACKUP_FILE="${PBO_BACKUP_DIR}/pbo-$(date +%Y%m%d-%H%M%S)-${version}.dump"
  pbo_info "Backing up the database to ${BACKUP_FILE}"
  (umask 077 && runuser -u postgres -- pg_dump --format=custom "${PBO_DB}" >"${partial}")
  sync "${partial}"
  mv -fT "${partial}" "${BACKUP_FILE}"
  # Keep the most recent dumps only.
  find "${PBO_BACKUP_DIR}" -maxdepth 1 -name 'pbo-*.dump' -printf '%T@ %p\n' | sort -rn |
    tail -n +$((KEEP_BACKUPS + 1)) | cut -d' ' -f2- | xargs -r rm -f
  pbo_ok "database backed up"
}

pbo_run_migrations() {
  pbo_info "Applying database migrations"
  (
    set -a
    # shellcheck disable=SC1090
    . "${PBO_ENV}"
    set +a
    cd "${PBO_DIR}/apps/api"
    PYTHONDONTWRITEBYTECODE=1 "${PBO_DIR}/.venv/bin/python" -c '
from app.db.migrate import run_migrations
from app.db.session import engine
run_migrations(engine)
'
  )
}

# Into a second database first; the present one is only replaced, in one
# transaction, by a complete copy.
pbo_restore_database() {
  if [[ ! -f "${BACKUP_FILE}" ]]; then
    pbo_warn "the database backup is missing: ${BACKUP_FILE}"
    return 1
  fi
  pbo_info "Restoring the database from ${BACKUP_FILE}"
  runuser -u postgres -- dropdb --if-exists --force "${RESTORE_DB_NAME}" || return 1
  runuser -u postgres -- createdb -O "${PBO_USER}" -E UTF8 --locale=C.UTF-8 -T template0 "${RESTORE_DB_NAME}" || return 1
  runuser -u postgres -- pg_restore --exit-on-error --dbname "${RESTORE_DB_NAME}" --no-owner --role "${PBO_USER}" <"${BACKUP_FILE}" || return 1
  runuser -u postgres -- dropdb --if-exists --force "${REPLACED_DB_NAME}" || return 1
  runuser -u postgres -- psql -q -d postgres -v ON_ERROR_STOP=1 --single-transaction \
    -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('${PBO_DB}', '${RESTORE_DB_NAME}')" \
    -c "ALTER DATABASE ${PBO_DB} RENAME TO ${REPLACED_DB_NAME}" \
    -c "ALTER DATABASE ${RESTORE_DB_NAME} RENAME TO ${PBO_DB}" >/dev/null || return 1
  runuser -u postgres -- dropdb --if-exists --force "${REPLACED_DB_NAME}" ||
    pbo_warn "the database ${REPLACED_DB_NAME} (failed version) can be deleted."
  pbo_ok "database restored"
}

# --- Rollback and recovery -------------------------------------------------------------------

# The unit, the units of the updates and the `update` command of the version in place.
pbo_apply_system_files() {
  local lib="${PBO_DIR}/scripts/install/pbo-install.sh"
  (
    # Followed at the top of this file; again here, SC2031 would be reported everywhere.
    # shellcheck source=/dev/null
    source "${lib}"
    pbo_write_service
    pbo_install_update_command
  ) || return 1
  # An older version does not know the request of the web UI.
  if ! grep -q "pbo-update.path" "${lib}"; then
    systemctl disable --quiet --now pbo-update.path pbo-update-recover.service 2>/dev/null || true
    rm -f "${PBO_SYSTEMD_DIR:?}/pbo-update.path" "${PBO_SYSTEMD_DIR:?}/pbo-update-recover.service"
  fi
}

pbo_start_service() {
  # The hold ends here: from now on PBO may also start by itself after a cut.
  rm -f "${HOLD_FILE}"
  sync "${PBO_UPDATE_DIR}"
  systemctl reset-failed pbo.service 2>/dev/null || true
  systemctl start pbo.service && pbo_wait_healthy 120
}

# Puts the previous version back. Can be cut and run again at any point.
# $1: code, $2: reason. 1 when PBO is not running again.
pbo_rollback() {
  local code="$1" reason="$2"
  set +e
  CRITICAL=0
  pbo_warn "update failed (${reason}): putting ${FROM} back"
  if [[ "${STEP}" != "restart" ]]; then
    : >"${HOLD_FILE}"
    # `undo`: the migrations may have begun, the database goes back too. This
    # state is also the one a rollback cut in the middle starts from again.
    case "${STEP}" in
      migrate | system | start) pbo_write_state undo ;;
    esac
    systemctl stop pbo.service
    # Only there once the swap has begun: the one before was deleted first.
    if [[ "${STEP}" != "stop" && "${STEP}" != "dump" && -d "${PREVIOUS_DIR}" ]]; then
      rm -rf "${FAILED_DIR:?}"
      if [[ -d "${PBO_DIR}" ]]; then mv -T "${PBO_DIR}" "${FAILED_DIR}"; fi
      if ! mv -T "${PREVIOUS_DIR}" "${PBO_DIR}"; then
        pbo_write_status rollback_failed code_not_restored "${reason}"
        pbo_warn "the previous code could not be put back: it is in ${PREVIOUS_DIR}. Run \`update --recover\` once this is fixed."
        return 1
      fi
      pbo_info "previous code restored"
    fi
    if [[ "${STEP}" == "undo" ]] && ! pbo_restore_database; then
      # The previous code does not know the new schema: PBO stays off.
      pbo_write_status rollback_failed database_not_restored "${reason}"
      pbo_warn "the database could not be restored: its backup is ${BACKUP_FILE}, and PBO stays stopped. Run \`update --recover\` once this is fixed."
      return 1
    fi
    pbo_apply_system_files || pbo_warn "the service files of ${FROM} were not all written back"
    pbo_write_state restart
  fi
  pbo_clear_stage
  if pbo_start_service; then
    rm -f "${STATE_FILE}"
    pbo_write_status rolled_back "${code}" "${reason}"
    pbo_warn "update rolled back: $(cat "${PBO_DIR}/VERSION") is running again."
    return 0
  fi
  # Nothing left to undo: a new `update` starts from here.
  rm -f "${STATE_FILE}"
  pbo_write_status rollback_failed not_healthy "${reason}"
  pbo_warn "${FROM} is back but does not answer: journalctl -u pbo.service -n 80"
  return 1
}

# An update was cut (power, kill): finish it when only the start was left, undo
# it otherwise.
pbo_recover() {
  [[ -f "${STATE_FILE}" ]] || return 0
  pbo_read_state
  pbo_warn "the update to ${TO:-?} was interrupted (step ${STEP}): putting things back in order"
  if [[ "${STEP}" == "start" ]] && pbo_start_service; then
    pbo_finish
    return 0
  fi
  pbo_rollback interrupted "the update was interrupted" || exit 1
  set -e
}

pbo_finish() {
  STEP="done"
  pbo_write_status success
  rm -f "${STATE_FILE}"
  pbo_ok "updated to $(cat "${PBO_DIR}/VERSION") (previous code kept in ${PREVIOUS_DIR}, database backup ${BACKUP_FILE})."
}

# The one way out, whatever stopped the script: an error, a refusal, Ctrl-C, a
# stop of the service.
pbo_on_exit() {
  local status=$? code reason
  trap - EXIT ERR
  trap '' INT TERM HUP
  set +e
  code="${PBO_ERROR_CODE:-${STEP}_failed}"
  reason="${FAIL_MESSAGE:-${FAIL_COMMAND:-stopped at step ${STEP}}}"
  if ((CRITICAL)); then
    status=1
    pbo_rollback "${code}" "${reason}"
  elif ((WAITING_RESULT)); then
    pbo_clear_stage
    pbo_write_status failed "${code}" "${reason}"
  fi
  pbo_stop_journal
  exit "${status}"
}

# Phase 5g: bring the agents to the build this version ships, when
# "Update agents automatically" is on (Settings). Never fails the app update.
pbo_update_agents() {
  pbo_info "Agents: checking their version"
  (
    set -a
    # shellcheck disable=SC1090
    . "${PBO_ENV}"
    set +a
    cd "${PBO_DIR}/apps/api"
    PYTHONDONTWRITEBYTECODE=1 timeout 900 "${PBO_DIR}/.venv/bin/python" -m app.agent_update_cli
  ) || pbo_warn "agent update did not complete: see Integrations > Agents (the app itself is updated)"
}

pbo_update_main() {
  pbo_update_parse_args "$@"
  pbo_require_root
  if ((REQUESTED)); then
    pbo_take_request
    PBO_REF="" PBO_TARBALL="" PBO_REPO="${PBO_DEFAULT_REPO}" PBO_RELEASES_URL="" REPO_GIVEN=""
    FORCE=0 ALLOW_DOWNGRADE=0 EVEN_IF_BUSY=0
  fi
  pbo_read_update_conf
  [[ -z "${REPO_GIVEN}" ]] || PBO_REPO="${REPO_GIVEN}"

  pbo_prepare_update_dir
  pbo_lock
  trap pbo_on_exit EXIT
  trap 'FAIL_COMMAND="command failed: ${BASH_COMMAND} (line ${LINENO})"' ERR
  trap 'exit 130' INT
  trap 'exit 143' TERM
  # A closed terminal does not stop the update.
  trap '' HUP PIPE
  pbo_start_journal

  pbo_recover
  if ((RECOVER_ONLY)); then
    exit 0
  fi

  # Leftovers of an update cut before it touched anything.
  pbo_clear_stage
  STEP="check"
  BACKUP_FILE=""
  TO=""
  FROM="$(head -n1 "${PBO_DIR}/VERSION" 2>/dev/null || echo unknown)"
  STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  WAITING_RESULT=1
  pbo_write_status running
  pbo_choose_version
  if [[ -z "${PBO_TARBALL}" && "${TO}" == "${FROM}" ]] && ((!FORCE)); then
    WAITING_RESULT=0
    pbo_write_status up_to_date
    pbo_ok "already up to date (${FROM})."
    exit 0
  fi
  pbo_info "Updating ${FROM} -> ${TO}"
  pbo_operations check
  # The app refuses a non-UTF8 database: fix an empty one, stop on a full one.
  pbo_ensure_utf8_database
  pbo_check_room

  STEP="download"
  pbo_write_status running
  pbo_fetch_source "${STAGE_DIR}"
  pbo_build_web "${STAGE_DIR}"
  pbo_check_schema

  # From here PBO starts nothing new; it opens again when it reads the result.
  STEP="close"
  pbo_write_status running
  pbo_operations close "${FROM}" "${TO}"

  CRITICAL=1
  WAITING_RESULT=0
  # The state first: a hold without a state would keep PBO off for ever.
  pbo_write_state stop
  : >"${HOLD_FILE}"
  pbo_info "Stopping pbo.service"
  systemctl stop pbo.service

  # After the stop: nothing PBO wrote can be missing from it.
  pbo_write_state dump
  pbo_backup_database

  # First: from the next step on, this directory can only be the version replaced now.
  rm -rf "${PREVIOUS_DIR:?}"
  pbo_write_state swap
  mv -T "${PBO_DIR}" "${PREVIOUS_DIR}"
  mv -T "${STAGE_DIR}" "${PBO_DIR}"

  pbo_write_state python
  pbo_setup_venv "${PBO_DIR}"
  chown -R root:root "${PBO_DIR}"
  chmod -R go-w "${PBO_DIR}"

  pbo_write_state migrate
  pbo_run_migrations

  # The units and the `update` command of the new version.
  pbo_write_state system
  pbo_apply_system_files

  pbo_write_state start
  pbo_info "Starting pbo.service"
  pbo_start_service || pbo_stop not_healthy "the new version does not answer (/health)"
  CRITICAL=0
  pbo_finish
  pbo_update_agents
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  pbo_update_main "$@"
  # The file may have been replaced while it ran: nothing is read after this line.
  exit
fi
