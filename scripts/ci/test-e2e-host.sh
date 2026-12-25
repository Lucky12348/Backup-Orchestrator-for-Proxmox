#!/usr/bin/env bash
# Tests of scripts/e2e/pbo-e2e-host.sh (run in CI, as root: it checks owners).
#   sudo bash scripts/ci/test-e2e-host.sh
# ssh, qm, curl, systemctl, systemd-run and the USB script are simulated: nothing
# here touches a real host.
# shellcheck disable=SC2034  # variables read by the sourced script
set -uo pipefail
[[ "$(id -u)" == 0 ]] || { echo "run as root" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
chmod 755 "${TMP}"
SHA=0123456789abcdef0123456789abcdef01234567

mkdir "${TMP}/bin" "${TMP}/root"
export CALLS="${TMP}/calls" T="${TMP}" SHA
fake() { cat >"${TMP}/bin/$1"; chmod 755 "${TMP}/bin/$1"; }
fake qm <<'SH'
#!/bin/bash
echo "qm $*" >>"${CALLS}"
[[ "$*" == "config 200" ]] && printf 'cores: 2\nname: %s\n' "$(cat "${T}/vm-name")"
SH
fake curl <<'SH'
#!/bin/bash
echo "curl $*" >>"${CALLS}"
cat "${T}/github"
SH
fake systemctl <<'SH'
#!/bin/bash
echo "systemctl $*" >>"${CALLS}"
[[ "$1" != show ]] || { [[ -e "${T}/active" ]] && echo deactivating || echo inactive; }
SH
fake systemd-run <<'SH'
#!/bin/bash
printf '%s\n' "systemd-run $*" >>"${CALLS}"
SH
# The test VM: its name, the download, the test program ("${T}/program"), the mounts.
fake ssh <<'SH'
#!/bin/bash
while [[ "$1" != -- ]]; do shift; done
shift 2
echo "ssh $*" >>"${CALLS}"
case "$*" in
  "hostname -s") cat "${T}/host-name" ;;
  *"--cleanup"*) echo "cleanup output" ;;
  *"--sha"*) exec bash "${T}/program" ;;
  *mountinfo*) cat "${T}/mounts" ;;
  *raw.githubusercontent.com*) [[ ! -e "${T}/no-download" ]] ;;
esac
SH
fake usb <<'SH'
#!/bin/bash
echo "usb $*" >>"${CALLS}"
[[ ! -e "${T}/usb-broken" ]]
SH
fake notify <<'SH'
#!/bin/bash
echo "notify $*" >>"${CALLS}"
SH
echo key >"${TMP}/key"
chmod 600 "${TMP}/key"

write_conf() {
  {
    printf '%s\n' "# comment" "" "REPO=someone/project" "VM_ID=200" "VM_NAME=test-host" "SSH_ADDRESS=192.0.2.10" "SSH_KEY=${TMP}/key" \
      "SSH_KNOWN_HOSTS=${TMP}/key" "USB_SCRIPT=${TMP}/bin/usb" "USB_DISKS=a b" "NOTIFY_COMMAND=${TMP}/bin/notify"
    (($# == 0)) || printf '%s\n' "$@"
  } >"${TMP}/conf"
  chmod 600 "${TMP}/conf"
}

reset() {
  rm -rf "${TMP}/state" "${TMP}/active" "${TMP}/usb-broken" "${TMP}/no-download"
  : >"${CALLS}"
  echo test-host >"${TMP}/vm-name"
  echo test-host >"${TMP}/host-name"
  echo 0 >"${TMP}/mounts"
  echo "${SHA}" >"${TMP}/github"
  : >"${TMP}/program"
  write_conf
}

# One command of the script, in a shell of its own, with the paths above.
cat >"${TMP}/run" <<SH
#!/bin/bash
export PBO_E2E_SOURCED=1
source "${ROOT}/scripts/e2e/pbo-e2e-host.sh"
PATH="${TMP}/bin:\${PATH}" CONF="${TMP}/conf" STATE_DIR="${TMP}/state" LOCK="${TMP}/lock"
if [[ "\$1" == call ]]; then shift; load_config; "\$@"; else main "\$@"; fi
SH
run() { bash "${TMP}/run" "$@"; }

failures=0
ok() { echo "ok    $1"; }
bad() {
  echo "FAIL  $1"
  failures=$((failures + 1))
}
expect() { # <what> <expected> <observed>
  if [[ "$2" == "$3" ]]; then ok "$1"; else bad "$1: expected '$2', got '$3'"; fi
}
accepts() { if (run call "${@:2}") >/dev/null 2>&1; then ok "accepted: $1"; else bad "should be accepted: $1"; fi; }
refuses() { if (run call "${@:2}") >/dev/null 2>&1; then bad "should be refused: $1"; else ok "refused: $1"; fi; }
that() { if "${@:2}" >/dev/null 2>&1; then ok "$1"; else bad "$1"; fi; }
not() { ! "$@"; }
orders() { grep '^usb ' "${CALLS}" | tr '\n' ';'; }

# --- arguments -------------------------------------------------------------------------
reset
for ref in main public-release v0.2.0 feature/x "${SHA}"; do accepts "ref ${ref}" valid_ref "${ref}"; done
# shellcheck disable=SC2016  # literal on purpose
for ref in "" -x --only ../x a..b a//b a/ 'a b' 'a;reboot' '$(reboot)' '`id`' $'a\nb' 'a?b' 'a#b' 'a%2e' "$(printf 'a%.0s' {1..201})"; do
  refuses "ref '${ref:0:20}'" valid_ref "${ref}"
done
accepts sha valid_sha "${SHA}"
for sha in "" main "${SHA}0" "${SHA^^}" "${SHA:0:39}g" "${SHA:0:12}" "${SHA}"$'\n'; do refuses "sha '${sha}'" valid_sha "${sha}"; done
accepts only valid_only 3,4,14
for only in "" "3," ,3 '3 4' '3;id' a 1234; do refuses "only '${only}'" valid_only "${only}"; done
accepts "disk a" allowed_disk a
for name in "" c ab 'a b' 'a*' '*' ../a -a "a;id"; do refuses "disk '${name}'" allowed_disk "${name}"; done

# --- configuration -------------------------------------------------------------------------
# shellcheck disable=SC2016  # literal on purpose
for line in 'VM_ID=2 0' 'VM_ID=1;id' 'REPO=../x' 'SSH_ADDRESS=-oProxyCommand=id' 'SSH_ADDRESS=a b' 'USB_SCRIPT=usb' 'USB_SCRIPT=/tmp/../x' \
  'USB_SCRIPT=/bin/sh -c id' 'USB_DISKS=a ../b' 'USB_DISKS=' 'TIMEOUT_MINUTES=0' 'DEFAULT_REF=-x' 'EVIL=1' 'touch /tmp/x' 'NOTIFY_COMMAND=/absent'; do
  write_conf "${line}"
  refuses "configuration ${line}" true
done
# shellcheck disable=SC2016
write_conf 'VM_NAME=$(touch '"${TMP}"'/executed)'
refuses "configuration with a command" true
that "the configuration is never executed" test ! -e "${TMP}/executed"
write_conf
accepts "configuration" true
chmod 644 "${TMP}/conf"
refuses "configuration readable by others" true
write_conf
chmod 777 "${TMP}/bin/usb"
refuses "USB script that others can change" true
chmod 755 "${TMP}/bin/usb"
chown 1000 "${TMP}/key"
refuses "ssh key of another user" true
chown 0 "${TMP}/key"

# --- the protocol -----------------------------------------------------------------------------
# A whole run: what the program prints comes from "${TMP}/program", its answers go to "${TMP}/got".
session() { run _run "${SHA}" >/dev/null 2>&1; }

reset
cat >"${TMP}/program" <<'SH'
printf '@@USB plug a\n'; read -r x; echo "$x" >>"${T}/got"
printf '@@USB unplug b\n'; read -r x; echo "$x" >>"${T}/got"
printf '@@USB plug c\n'; read -r x; echo "$x" >>"${T}/got"
printf '===== PBO E2E REPORT =====\nall good\n'
SH
rm -f "${TMP}/got"
session
expect "exit code of the program" 0 $?
expect "exact orders are obeyed, others refused" "usb plug a;usb unplug b;" "$(orders)"
expect "answers" "ok;ok;error: disk not allowed;" "$(tr '\n' ';' <"${TMP}/got")"
expect "report" "all good" "$(run report)"
expect "the disk that is out is written down" b "$(cat "${TMP}/state/unplugged")"

reset
cat >"${TMP}/program" <<'SH'
printf '%s\n' ' @@USB unplug a' '@@USB unplug a ' '@@USB  unplug a' '@@USB unplug  a' '@@USB UNPLUG a' '@@USB unplug a b' '@@USB unplug a;id' \
  '@@USB unplug' '@@USB unplug $(id)' '@@USB unplug *' '@@USB unplug ../a' '@@USB format a' '@@usb unplug a' 'x@@USB unplug a' '@@USB	unplug a' '@@@USB unplug a' '@@USB unplug a#'
printf '@@USB unplug a\r\n'
printf '@@\0USB unplug a\n\0@@USB unplug a\n@@USB unplug a\0\n'
printf '\033]0;x\007@@USB unplug a\n'
printf 'x%.0s' {1..4096}; printf '@@USB unplug a\n'
printf 'x%.0s' {1..5000}; printf '\n'
printf '@@USB unplug'; sleep 6; printf ' ab\n'
printf 'junk'; sleep 6; printf '@@USB unplug a\n'
printf '@@USB unplug a'
SH
session
expect "hostile lines: no order" "" "$(orders)"
expect "control characters never reach the log" 0 "$(LC_ALL=C grep -c $'[\001-\010\013-\037]' "${TMP}/state/run.log")"
that "line too long: said" grep "line too long" "${TMP}/state/run.log"

reset
echo 'for i in {1..21000}; do echo flood; done; echo "@@USB plug a"; read -r x' >"${TMP}/program"
session
expect "the log is bounded, the orders still pass" "20000 usb plug a;" "$(grep -c flood "${TMP}/state/run.log") $(orders)"

# --- the target ----------------------------------------------------------------------------------
for file in vm-name host-name; do
  reset
  echo production >"${TMP}/${file}"
  echo 'echo "@@USB unplug a"; read -r x' >"${TMP}/program"
  session
  expect "wrong ${file}: refused" 3 $?
  expect "wrong ${file}: nothing is done" "" "$(orders)$(grep -E 'python3|raw.github' "${CALLS}")"
done
reset
touch "${TMP}/no-download"
session
expect "download refused" 3 $?
that "no older program runs instead" not grep python3 "${CALLS}"
reset
(exec 9>"${TMP}/lock"; flock 9; session)
expect "one run at a time" 3 $?

# --- the end of a run: the disk is always back -----------------------------------------------------
reset
echo 'echo "@@USB unplug b"; read -r x; kill -9 $$' >"${TMP}/program"
session
run _finish
expect "program killed: disk plugged back, cleanup played" "usb unplug b;usb plug b; 1" "$(orders) $(grep -c -- --cleanup "${CALLS}")"
expect "notification" "notify ERROR ${SHA}" "$(grep ^notify "${CALLS}" | cut -d' ' -f1-3)"

reset
echo 'echo "@@USB plug b"; read -r x; exit 1' >"${TMP}/program"
session
echo 1 >"${TMP}/mounts"
run _finish
expect "still mounted: unplugged, plugged back" "usb plug b;usb unplug b;usb plug b;" "$(orders)"
expect "failure announced" "notify FAIL ${SHA}" "$(grep ^notify "${CALLS}" | cut -d' ' -f1-3)"

reset
echo 'exit 3' >"${TMP}/program"
session
run _finish
expect "refused before any order: the disk is not touched" "" "$(orders)"
expect "refusal announced" ERROR "$(cat "${TMP}/state/last")"

reset
cat >"${TMP}/program" <<'SH'
echo "@@USB unplug b"; read -r x
read -r order; echo "$order" >"${T}/got"
echo "@@USB plug b"; read -r x
exit 2
SH
bash "${TMP}/run" _run "${SHA}" >/dev/null 2>&1 &
pid=$!
for _ in {1..100}; do [[ -s "${TMP}/state/unplugged" ]] && break; sleep 0.1; done
kill -TERM "${pid}"
wait "${pid}"
expect "stop: the program is asked, and ends by itself" "2 stop usb unplug b;usb plug b;" "$? $(cat "${TMP}/got") $(orders)"

# --- start, status, watch ----------------------------------------------------------------------------
# `start` checks its own file: it runs from a copy that belongs to root.
install -m 0755 "${ROOT}/scripts/e2e/pbo-e2e-host.sh" "${TMP}/root/pbo-e2e"
sed -i "s|scripts/e2e/pbo-e2e-host.sh|x|; s|source \".*\"|source \"${TMP}/root/pbo-e2e\"|" "${TMP}/run"
reset
run start main --only 3,4 >/dev/null
expect "start" 0 $?
that "transient unit" grep "^systemd-run .*KillMode=mixed .*ExecStopPost=${TMP}/root/pbo-e2e _finish ${TMP}/root/pbo-e2e _run ${SHA} --only 3,4\$" "${CALLS}"
for bad_args in "main --evil" "main --only x" "-x"; do
  : >"${CALLS}"
  # shellcheck disable=SC2086  # several words on purpose
  that "start ${bad_args}: refused" not run start ${bad_args}
  expect "nothing started" 0 "$(grep -c -E 'systemd-run|curl' "${CALLS}")"
done
echo '<html>' >"${TMP}/github"
that "a strange answer of GitHub is refused" not run start main
echo "${SHA}" >"${TMP}/github"
touch "${TMP}/active"
that "start refused while a run is in progress" not run start main
chmod 775 "${TMP}/root/pbo-e2e"
rm "${TMP}/active"
that "start refused from a script others can change" not run start main
chmod 755 "${TMP}/root/pbo-e2e"

reset
touch "${TMP}/active"
run watch >/dev/null 2>&1
rm "${TMP}/active"
run watch >/dev/null
run watch >/dev/null
expect "watch: once per commit, a busy bench is tried again" 1 "$(grep -c ^systemd-run "${CALLS}")"
echo "f${SHA:1}" >"${TMP}/github"
run watch >/dev/null
expect "watch: a new commit starts a run" 2 "$(grep -c ^systemd-run "${CALLS}")"

echo
if ((failures)); then
  echo "${failures} failure(s)"
  exit 1
fi
echo "all good"
