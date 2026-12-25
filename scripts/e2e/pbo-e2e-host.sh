#!/usr/bin/env bash
# End-to-end bench of PBO, part that runs on the OUTER Proxmox host (docs/E2E.md).
#
#   pbo-e2e start [ref] [--only 3,4] [--keep]   returns at once
#   pbo-e2e status | report | stop
#   pbo-e2e watch                               for the timer: one run per commit
#
# Installed by hand, once. Nothing that comes from the repository ever runs here:
# the test program is downloaded and run INSIDE the test VM, through ssh. This
# script reads what it prints and obeys two exact lines only,
#   @@USB plug <name>      @@USB unplug <name>
# with <name> in USB_DISKS. Everything else is written to the log.
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8

CONF=/etc/pbo-e2e.conf
STATE_DIR=/var/lib/pbo-e2e
LOCK=/run/lock/pbo-e2e.lock
UNIT=pbo-e2e
REMOTE_DIR=/root/.pbo-e2e
REMOTE_PROGRAM="${REMOTE_DIR}/pbo_e2e.py"
MARK="===== PBO E2E REPORT ====="
MAX_LINE=4096
MAX_LOG_LINES=20000

declare -A CFG=()
SSH=()
OPTIONS=()
STOPPING=0

die() {
  echo "ERROR: $*" >&2
  exit 3
}
note() { echo "[host] $*" >>"${STATE_DIR}/run.log"; }

# --- arguments and configuration: refused unless they match exactly ------------------
valid_ref() { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$ && "$1" != *..* && "$1" != *//* && "$1" != */ ]]; }
valid_sha() { [[ "$1" =~ ^[0-9a-f]{40}$ ]]; }
valid_only() { [[ "$1" =~ ^[0-9]{1,3}(,[0-9]{1,3}){0,99}$ ]]; }
valid_name() { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$ ]]; }
valid_path() { [[ "$1" =~ ^/[A-Za-z0-9._/-]+$ && "$1" != *..* ]]; }

allowed_disk() {
  local name
  valid_name "$1" || return 1
  for name in ${CFG[USB_DISKS]}; do
    [[ "${name}" == "$1" ]] && return 0
  done
  return 1
}

# A file only root can change.
trusted_file() {
  local owner mode
  [[ -f "$1" && ! -L "$1" ]] || return 1
  read -r owner mode < <(stat -c '%u %a' "$1") || return 1
  [[ "${owner}" == 0 ]] && (((8#${mode} & 8#022) == 0))
}

# KEY=value lines, read as text: the file is never executed.
parse_config() {
  local line key
  CFG=([TIMEOUT_MINUTES]=60 [DEFAULT_REF]=main [NOTIFY_COMMAND]="")
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^[[:space:]]*(#.*)?$ ]] && continue
    [[ "${line}" =~ ^([A-Z_]+)=(.*)$ ]] || die "configuration: not a KEY=value line"
    key="${BASH_REMATCH[1]}"
    case "${key}" in
      REPO | DEFAULT_REF | VM_ID | VM_NAME | SSH_ADDRESS | SSH_KEY | SSH_KNOWN_HOSTS | USB_SCRIPT | USB_DISKS | TIMEOUT_MINUTES | NOTIFY_COMMAND)
        CFG["${key}"]="${BASH_REMATCH[2]}"
        ;;
      *) die "configuration: unknown key ${key}" ;;
    esac
  done <"$1"
}

check_config() {
  local key name
  for key in REPO VM_ID VM_NAME SSH_ADDRESS SSH_KEY SSH_KNOWN_HOSTS USB_SCRIPT USB_DISKS; do
    [[ -n "${CFG[${key}]:-}" ]] || die "configuration: ${key} is missing"
  done
  [[ "${CFG[REPO]}" =~ ^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$ ]] || die "configuration: REPO"
  valid_ref "${CFG[DEFAULT_REF]}" || die "configuration: DEFAULT_REF"
  [[ "${CFG[VM_ID]}" =~ ^[1-9][0-9]{2,8}$ ]] || die "configuration: VM_ID"
  [[ "${CFG[VM_NAME]}" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,62}$ ]] || die "configuration: VM_NAME"
  [[ "${CFG[SSH_ADDRESS]}" =~ ^[A-Za-z0-9][A-Za-z0-9.:-]*$ ]] || die "configuration: SSH_ADDRESS"
  [[ "${CFG[TIMEOUT_MINUTES]}" =~ ^[1-9][0-9]{0,2}$ ]] || die "configuration: TIMEOUT_MINUTES"
  for key in SSH_KEY SSH_KNOWN_HOSTS USB_SCRIPT ${CFG[NOTIFY_COMMAND]:+NOTIFY_COMMAND}; do
    valid_path "${CFG[${key}]}" || die "configuration: ${key} is not a plain absolute path"
    trusted_file "${CFG[${key}]}" || die "${CFG[${key}]} must be a file that only root can change"
  done
  for name in ${CFG[USB_DISKS]}; do
    valid_name "${name}" || die "configuration: USB_DISKS"
  done
}

load_config() {
  [[ "$(id -u)" == 0 ]] || die "run as root"
  trusted_file "${CONF}" && [[ "$(stat -c '%a' "${CONF}")" == 600 ]] || die "${CONF} must belong to root, mode 600"
  parse_config "${CONF}"
  check_config
  SSH=(ssh -T -i "${CFG[SSH_KEY]}" -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=${CFG[SSH_KNOWN_HOSTS]}" -o GlobalKnownHostsFile=/dev/null -o ConnectTimeout=15
    -o ServerAliveInterval=15 -o ServerAliveCountMax=8 -o ForwardAgent=no -o ForwardX11=no -o ClearAllForwardings=yes
    -- "root@${CFG[SSH_ADDRESS]}")
  install -d -m 0700 "${STATE_DIR}"
}

# Every word sent there is a constant of this script or was validated above.
remote() { "${SSH[@]}" "$@" </dev/null; }

parse_options() {
  OPTIONS=()
  while (($#)); do
    case "$1" in
      --only)
        valid_only "${2:-}" || die "--only takes numbers separated by commas"
        OPTIONS+=(--only "$2")
        shift 2
        ;;
      --keep)
        OPTIONS+=(--keep)
        shift
        ;;
      *) die "unknown option (start [ref] [--only 3,4] [--keep])" ;;
    esac
  done
}

# The VM of the configuration, and no other machine.
check_target() {
  local name
  name="$(qm config "${CFG[VM_ID]}" 2>/dev/null | sed -n 's/^name: //p')" || true
  [[ "${name}" == "${CFG[VM_NAME]}" ]] || die "VM ${CFG[VM_ID]} is not named ${CFG[VM_NAME]}: refused"
  name="$(remote hostname -s)" || die "no ssh access to the test VM"
  [[ "${name}" == "${CFG[VM_NAME]}" ]] || die "the machine at SSH_ADDRESS is not ${CFG[VM_NAME]}: refused"
}

resolve_ref() {
  local sha
  sha="$(curl -fsSL --proto '=https' --max-time 30 -A pbo-e2e -H 'Accept: application/vnd.github.sha' \
    "https://api.github.com/repos/${CFG[REPO]}/commits/$1")" || die "GitHub does not know $1 in ${CFG[REPO]}"
  valid_sha "${sha}" || die "GitHub did not answer with a commit"
  echo "${sha}"
}

# --- USB ------------------------------------------------------------------------------
# `unplugged` holds the name of the disk that is out: `_finish` puts it back.
usb() {
  local action="$1" name="$2"
  echo "${name}" >"${STATE_DIR}/disk"
  if [[ "${action}" == unplug ]]; then
    echo "${name}" >"${STATE_DIR}/unplugged"
  fi
  timeout 60 "${CFG[USB_SCRIPT]}" "${action}" "${name}" </dev/null >>"${STATE_DIR}/run.log" 2>&1 || return 1
  if [[ "${action}" == plug ]]; then
    rm -f "${STATE_DIR}/unplugged"
  fi
}

# One line of the test program. The answer, if any, goes to file descriptor $2.
handle_line() {
  local line="$1" answer="$2" action name
  if [[ "${line}" =~ ^@@USB\ (plug|unplug)\ ([A-Za-z0-9_-]+)$ ]]; then
    action="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}"
    if ! allowed_disk "${name}"; then
      note "refused: this disk is not in USB_DISKS"
      echo "error: disk not allowed" >&"${answer}" || true
    elif usb "${action}" "${name}"; then
      note "USB ${action} ${name}: done"
      echo ok >&"${answer}" || true
    else
      note "USB ${action} ${name}: failed"
      echo "error: the USB script failed" >&"${answer}" || true
    fi
  elif ((LOGGED < MAX_LOG_LINES)); then
    LOGGED=$((LOGGED + 1))
    printf '%s\n' "${line}" >>"${STATE_DIR}/run.log"
  fi
}

# Reads whole lines from $1 until its end. A line cut by the 5 s timeout or by the
# length limit is never taken for a line of its own.
bridge() {
  local from="$1" answer="$2" line="" part code overlong=0 told=0
  LOGGED=0
  while :; do
    code=0
    IFS= read -r -t 5 -n "${MAX_LINE}" part <&"${from}" || code=$?
    if ((STOPPING && !told)); then
      told=1
      note "asked to stop"
      echo stop >&"${answer}" || true
    fi
    line+="${part}"
    if ((${#line} >= MAX_LINE)); then
      overlong=1 line=""
    fi
    if ((code > 128)) || ((${#part} == MAX_LINE)); then
      continue
    fi
    if ((code != 0)); then
      [[ -z "${line}" ]] || note "unfinished last line ignored"
      return 0
    fi
    if ((overlong)); then
      note "line too long, ignored"
    else
      handle_line "${line}" "${answer}"
    fi
    overlong=0 line=""
  done
}

# --- commands -----------------------------------------------------------------------------
cmd_start() {
  local ref="${CFG[DEFAULT_REF]}" sha self state
  if (($#)) && [[ "$1" != --* ]]; then
    ref="$1"
    shift
  fi
  valid_ref "${ref}" || die "not a branch, tag or commit"
  parse_options "$@"
  state="$(systemctl show -p ActiveState --value "${UNIT}.service")"
  [[ "${state}" == inactive || "${state}" == failed ]] || die "a run is already in progress (${state})"
  self="$(readlink -f "${BASH_SOURCE[0]}")"
  trusted_file "${self}" || die "${self} must be a file that only root can change"
  sha="$(resolve_ref "${ref}")"
  systemd-run --quiet --collect --unit="${UNIT}" --description="PBO end-to-end bench ${sha:0:12}" \
    --property=KillMode=mixed --property=TimeoutStopSec=1800 --property="RuntimeMaxSec=$((CFG[TIMEOUT_MINUTES] * 60))" \
    --property="ExecStopPost=${self} _finish" "${self}" _run "${sha}" ${OPTIONS[@]+"${OPTIONS[@]}"}
  echo "started: ${ref} = ${sha}. Follow it with: $(basename "${self}") status"
}

# In the transient unit.
cmd_run() {
  local sha="${1:-}" code=0 started="${SECONDS}" to from
  valid_sha "${sha}" || die "not a commit"
  shift
  parse_options "$@"
  exec 9>"${LOCK}"
  flock -n 9 || die "a run is already in progress"
  rm -f "${STATE_DIR}/result" "${STATE_DIR}/disk"
  echo "${sha}" >"${STATE_DIR}/sha"
  : >"${STATE_DIR}/run.log"
  exec 2>>"${STATE_DIR}/run.log"
  check_target
  remote "umask 077; mkdir -p ${REMOTE_DIR} && curl -fsSL --proto '=https' --max-time 60 -o ${REMOTE_PROGRAM} https://raw.githubusercontent.com/${CFG[REPO]}/${sha}/scripts/e2e/pbo_e2e.py" ||
    die "the test program of ${sha} could not be downloaded in the test VM"
  trap 'STOPPING=1' TERM INT
  trap '' PIPE
  # tr: bash drops NUL bytes, which could turn another line into an order; the
  # other control characters could play with the terminal that shows the log.
  coproc PROGRAM {
    "${SSH[@]}" "python3 -I -u ${REMOTE_PROGRAM} --sha ${sha} ${OPTIONS[*]}" 2>&1 9>&- | stdbuf -o0 tr '\000-\010\013-\037\177' '?'
  }
  # shellcheck disable=SC2153  # PROGRAM_PID is set by coproc
  local pid="${PROGRAM_PID}"
  exec {from}<&"${PROGRAM[0]}" {to}>&"${PROGRAM[1]}"
  bridge "${from}" "${to}"
  exec {to}>&-
  wait "${pid}" || code=$?
  echo "${code} $((SECONDS - started))" >"${STATE_DIR}/result"
  return "${code}"
}

# After the run, however it ended (failure, stop, timeout, kill): the disk is
# plugged in and unmounted, then the result is announced.
cmd_finish() {
  local code="" seconds=0 result name
  if [[ -s "${STATE_DIR}/unplugged" ]]; then
    read -r name <"${STATE_DIR}/unplugged"
    allowed_disk "${name}" && usb plug "${name}" && note "USB disk ${name} plugged back in"
  fi
  if [[ -s "${STATE_DIR}/result" ]]; then
    read -r code seconds <"${STATE_DIR}/result"
  fi
  # `disk` exists: the program gave a USB order, so it did start.
  if [[ -s "${STATE_DIR}/disk" ]]; then
    read -r name <"${STATE_DIR}/disk"
    if [[ ! "${code}" =~ ^[0-3]$ ]]; then
      note "the test program did not end by itself: cleaning up"
      timeout 1200 "${SSH[@]}" "python3 -I -u ${REMOTE_PROGRAM} --cleanup" </dev/null 2>&1 |
        tr '\000-\010\013-\037\177' '?' >>"${STATE_DIR}/run.log" || note "the cleanup failed, the next start does it again"
    fi
    if [[ "$(remote "grep -c ' /mnt/pbo/' /proc/1/mountinfo || true")" =~ ^[1-9] ]] && allowed_disk "${name}"; then
      note "the disk is still mounted: unplugging it and plugging it back in"
      usb unplug "${name}" || true
      usb plug "${name}" || note "USB disk ${name} is NOT plugged in"
    fi
  fi
  case "${code}" in
    0) result=PASS ;;
    1) result=FAIL ;;
    2) result=STOPPED ;;
    *) result=ERROR ;;
  esac
  echo "${result}" >"${STATE_DIR}/last"
  note "result: ${result}"
  if [[ -n "${CFG[NOTIFY_COMMAND]}" ]]; then
    timeout 60 "${CFG[NOTIFY_COMMAND]}" "${result}" "$(<"${STATE_DIR}/sha")" "${seconds}" </dev/null >>"${STATE_DIR}/run.log" 2>&1 || note "the notification command failed"
  fi
}

cmd_status() {
  local state
  state="$(systemctl show -p ActiveState --value "${UNIT}.service")"
  case "${state}" in
    active | activating | deactivating) echo "running (${state}), commit $(cat "${STATE_DIR}/sha" 2>/dev/null)" ;;
    *) echo "not running; last result: $(cat "${STATE_DIR}/last" 2>/dev/null || echo none)" ;;
  esac
  tail -n 5 "${STATE_DIR}/run.log" 2>/dev/null || true
}

cmd_report() {
  [[ -f "${STATE_DIR}/run.log" ]] || die "no run yet"
  if grep -qxF "${MARK}" "${STATE_DIR}/run.log"; then
    awk -v mark="${MARK}" '$0 == mark {n = 0; on = 1; next} on && !/^\[host\]/ && n < 40 {line[n++] = $0} END {for (i = 0; i < n; i++) print line[i]}' "${STATE_DIR}/run.log"
  else
    echo "no report: the run is in progress, or did not reach its end. Last lines:"
    tail -n 30 "${STATE_DIR}/run.log"
  fi
}

cmd_stop() {
  systemctl stop --no-block "${UNIT}.service" 2>/dev/null || die "no run in progress"
  echo "stopping: the test program cleans up first (a few minutes). See: status"
}

# Once per commit of DEFAULT_REF. A busy bench is tried again at the next pass.
cmd_watch() {
  local sha
  sha="$(resolve_ref "${CFG[DEFAULT_REF]}")"
  if [[ "$(cat "${STATE_DIR}/watched" 2>/dev/null)" == "${sha}" ]]; then
    return 0
  fi
  cmd_start "${sha}"
  echo "${sha}" >"${STATE_DIR}/watched"
}

main() {
  local command="${1:-}"
  (($# == 0)) || shift
  case "${command}" in
    start | status | report | stop | watch | _run | _finish)
      load_config
      "cmd_${command#_}" "$@"
      ;;
    *)
      sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      [[ "${command}" == -h || "${command}" == --help ]] || exit 3
      ;;
  esac
}

if [[ "${PBO_E2E_SOURCED:-0}" != 1 ]]; then
  main "$@"
fi
