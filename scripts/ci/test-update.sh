#!/usr/bin/env bash
# Tests of scripts/install/pbo-update.sh, without root and without a real system:
# PostgreSQL, systemd, curl, Python and the moves of files are simulated in a
# temporary directory.
#   bash scripts/ci/test-update.sh           # everything
#   bash scripts/ci/test-update.sh checks    # some cases: checks, versions, rollback, request
#   bash scripts/ci/test-update.sh cut 0 4   # one part in four of a sweep
#
# The two sweeps are the heart of it: every external command of an update is made
# to fail (`fail`), then the machine is cut at each of them (`cut`), one at a time.
# After each one, PBO must run, one version and its own database, nothing lost.
# Hundreds of updates, each starting hundreds of processes: Linux only. On Windows,
# run them in a container.
# shellcheck disable=SC2016  # the fakes expand their variables themselves
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d)"
export T
trap 'rm -rf "${T:?}"' EXIT
REAL_PYTHON="$(command -v python3 || command -v python)"
REAL_PATH="${PATH}"
export REAL_PYTHON REAL_PATH
FAILURES=0

# --- Simulated commands -------------------------------------------------------------------------
mkdir "${T}/bin"
fake() {
  { echo '#!/usr/bin/env bash'; echo 'source "${T}/tick"'; cat; } >"${T}/bin/$1"
  chmod 755 "${T}/bin/$1"
}
# Counts the calls; AT = the one that fails or cuts the power, MODE = fail |
# before | after (the command did its work, the script never knew). Runs at every
# call: builtins only, no `$(…)`. A sweep would otherwise start several times more
# processes.
cat >"${T}/tick" <<'SH'
PATH="${REAL_PATH}"
show() { local text=""; [[ -f "$1" ]] || return 1; IFS= read -r -d '' text <"$1"; printf '%s' "${text}"; }
n=0
[[ ! -e "${W}/count" ]] || read -r n <"${W}/count"
n=$((n + 1))
echo "${n}" >"${W}/count"
echo "${n} ${0##*/} $*" >>"${W}/calls"
cut_power() { local pid; read -r pid <"${W}/pid"; : >"${W}/cut"; kill -9 "${pid}"; exit 1; }
if [[ "${n}" == "${AT:-0}" ]]; then
  case "${MODE}" in
    fail) exit 1 ;;
    before) cut_power ;;
    after) trap cut_power EXIT ;;
  esac
fi
SH
for tool in mv rm; do fake "${tool}" <<<"${tool} \"\$@\""; done
# No other user here: owners are left out.
fake chown <<<'exit 0'
fake sync <<<'exit 0'
fake install <<'SH'
files=() directory=0
while (($#)); do
  case "$1" in
    -o | -g | -m) shift ;;
    -d) directory=1 ;;
    *) files+=("$1") ;;
  esac
  shift
done
if ((directory)); then mkdir -p "${files[@]}"; else cat "${files[0]}" >"${files[1]}" && chmod u+x "${files[1]}"; fi
SH
fake sleep <<<'exit 0'
fake git <<<'exit 1'
fake df <<'SH'
read -r free <"${W}/free"
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/x 1 1 ${free} 1% /"
SH
if ! command -v flock >/dev/null; then
  fake flock <<<'[[ ! -e "${W}/locked" ]]'
fi
# Released files: ${W}/releases/{list.json,<tag>/…}. /health: what runs.
fake curl <<'SH'
out="" url="" code=0
while (($#)); do
  case "$1" in
    -o) out="$2"; shift ;;
    -w) code=1; shift ;;
    --connect-timeout | --max-time) shift ;;
    -*) ;;
    *) url="$1" ;;
  esac
  shift
done
case "${url}" in
  https://127.0.0.1*) [[ -e "${W}/running" ]] && read -r version <"${W}/running" && [[ "${version}" != *broken* ]]; exit ;;
  */releases | */releases\?*) show "${W}/releases/list.json"; exit ;;
  */download/*) file="${W}/releases/${url#*/download/}" ;;
  *) exit 7 ;;
esac
if [[ -f "${file}" ]]; then
  cp "${file}" "${out}"
  ((!code)) || printf 200
else
  ((code)) && { printf 404; exit 0; }
  exit 22
fi
SH
fake systemctl <<'SH'
case "$1 ${2:-}" in
  "stop pbo.service")
    # What PBO writes until the last moment must survive a rollback.
    if [[ -e "${W}/running" ]]; then echo "written-before-stop" >>"${W}/db/pbo"; rm -f "${W}/running"; fi ;;
  "start pbo.service")
    [[ -e "${W}/update/hold" || -e "${W}/running" || ! -d "${W}/opt/pbo" ]] || show "${W}/opt/pbo/VERSION" >"${W}/running" ;;
  "is-active "*) [[ -e "${W}/running" ]] ;;
  "show "*) echo 226 ;; # gives up at once instead of two minutes
esac
SH
fake runuser <<'SH'
shift 3
tool="$1"; shift
db="${W}/db"
name="${!#}"
case "${tool}" in
  */python) "${tool}" "$@" ;; # no exec: it would drop the trap of `tick`
  pg_dump) show "${db}/${name}" ;;
  createdb) [[ ! -e "${db}/${name}" ]] && : >"${db}/${name}" ;;
  dropdb) rm -f "${db}/${name}" ;;
  pg_restore)
    [[ ! -e "${W}/restore-broken" ]] || { head -c 3 >"${db}/pbo_restore"; exit 1; }
    cat >"${db}/pbo_restore" ;;
  psql)
    case "$*" in
      *"RENAME TO"*) mv "${db}/pbo" "${db}/pbo_replaced" && mv "${db}/pbo_restore" "${db}/pbo" ;;
      *UPDATE_CHANNEL*) show "${W}/channel" ;;
      *version_num*) echo 0001 ;;
      *pg_database_size*) echo 5000000 ;;
      *data_directory*) echo "${W}/db" ;;
      *encoding*) echo UTF8 ;;
    esac ;;
esac
SH
fake python3 <<'SH'
if [[ "$1" == -I ]]; then "${REAL_PYTHON}" "$@"; exit; fi
mkdir -p "$3/bin" && cp "${T}/venv-python" "$3/bin/python" && cp "${T}/venv-python" "$3/bin/pip"
SH
cat >"${T}/venv-python" <<'SH'
#!/usr/bin/env bash
source "${T}/tick"
[[ "${0##*/}" != pip ]] || exit 0
case "$*" in
  *update_cli*)
    [[ "$*" == *agent_update_cli* ]] && exit 0
    if [[ -e "${W}/busy" ]]; then echo "A backup is running."; exit 3; fi
    [[ "$*" != *close* ]] || : >"${W}/closed" ;;
  *run_migrations*)
    echo "migrated" >>"${W}/db/pbo"
    read -r version <"${W}/opt/pbo/VERSION"
    [[ "${version}" != *badmigration* ]] ;;
esac
SH
chmod 755 "${T}/venv-python"

# --- A PBO installed in a directory --------------------------------------------------------------
release() { # tag [without] [prerelease]: an archive as release.yml makes it
  local tag="$1" name="pbo-${1#v}" dir="${W}/releases/$1"
  mkdir -p "${dir}/${name}"
  code "${dir}/${name}" "${tag}"
  mkdir -p "${dir}/${name}/apps/web/dist"
  : >"${dir}/${name}/apps/web/dist/index.html"
  tar -C "${dir}" -czf "${dir}/${name}.tar.gz" "${name}"
  (cd "${dir}" && sha256sum "${name}.tar.gz" >"${name}.tar.gz.sha256")
}
code() { # directory version
  mkdir -p "$1/scripts/install" "$1/apps/api/app/core" "$1/apps/api/app/db/migrations/versions"
  cp "${ROOT}"/scripts/install/*.sh "$1/scripts/install/"
  cp "${ROOT}/apps/api/app/core/versions.py" "$1/apps/api/app/core/"
  : >"$1/apps/api/app/update_cli.py"
  : >"$1/apps/api/pyproject.toml"
  echo 'revision = "0001"' >"$1/apps/api/app/db/migrations/versions/0001.py"
  echo "$2" >"$1/VERSION"
}
list() { # tag…, a tag with a suffix is a preview
  local tag sep=""
  {
    printf '['
    for tag in "$@"; do
      printf '%s{"tag_name": "%s", "draft": false, "prerelease": %s}' "${sep}" "${tag}" "$([[ "${tag}" == *-* ]] && echo true || echo false)"
      sep=", "
    done
    printf ']'
  } >"${W}/releases/list.json"
}
setup() { # name: a new machine running v1.0.0, v1.1.0 is published
  # Made once, then copied: the same machine every time.
  if [[ ! -d "${T}/machine" ]]; then
    W="${T}/machine.partial"
    new_machine
    mv "${W}" "${T}/machine"
  fi
  W="${T}/$1"
  rm -rf "${W:?}"
  cp -a "${T}/machine" "${W}"
  export W PBO_DIR="${W}/opt/pbo" PBO_ETC="${W}/etc" PBO_SYSTEMD_DIR="${W}/systemd" PBO_BIN_DIR="${W}/sbin" \
    PBO_BACKUP_DIR="${W}/backups" PBO_UPDATE_DIR="${W}/update" PBO_DATA_DIR="${W}/data" PBO_UPDATE_LINK=0
}
new_machine() {
  mkdir -p "${W}"/{opt,etc/tls,systemd,sbin,backups,update,data,db,releases}
  code "${W}/opt/pbo" v1.0.0
  mkdir -p "${W}/opt/pbo/.venv/bin"
  cp "${T}/venv-python" "${W}/opt/pbo/.venv/bin/python"
  echo 'ExecStart=/opt/pbo/.venv/bin/uvicorn app.main:app --port 8443 --ssl-certfile x' >"${W}/systemd/pbo.service"
  echo "X=1" >"${W}/etc/pbo.env"
  echo "seed" >"${W}/db/pbo"
  echo stable >"${W}/channel"
  echo 99999999 >"${W}/free"
  echo v1.0.0 >"${W}/running"
  release v1.1.0
  list v1.1.0 v1.0.0
}
update() { # options: OUT and CODE
  rm -f "${W}/count" "${W}/cut"
  # The simulated flock has no lock to lose; the real one goes with the last process.
  if [[ ! -e "${T}/bin/flock" ]]; then flock --wait 20 "${W}/update/lock" true; fi
  OUT="$(PATH="${T}/bin:${PATH}" AT="${AT:-0}" MODE="${MODE:-}" bash -c '
    echo $$ >"${W}/pid"
    source "${PBO_DIR}.runner"
    pbo_require_root() { :; }
    pbo_update_main "$@"
    exit' update "$@" 2>&1)"
  CODE=$?
}
runner() { cp "${ROOT}/scripts/install/pbo-update.sh" "${W}/opt/pbo.runner"; }

# --- Checks ----------------------------------------------------------------------------------------
bad() { echo "FAIL [${CASE}]: $*"; FAILURES=$((FAILURES + 1)); [[ -z "${OUT:-}" ]] || tail -n 12 <<<"${OUT}" | sed 's/^/    /'; }
status_is() {
  "${REAL_PYTHON}" -c '
import json, sys
status = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(0 if [status["state"], status["code"]][: len(sys.argv) - 2] == sys.argv[2:] else str(status))' \
    "${W}/update/status.json" "$@" || bad "status, expected $*"
}
says() { [[ "${OUT}" == *"$1"* ]] || bad "not said: $1"; }
untouched() { # refused before the stop
  [[ "$(cat "${W}/opt/pbo/VERSION")" == v1.0.0 && "$(cat "${W}/running" 2>&1)" == v1.0.0 && "$(cat "${W}/db/pbo")" == seed ]] || bad "something was changed"
  [[ ! -e "${W}/opt/pbo.new" && ! -e "${W}/opt/pbo.previous" && -z "$(ls "${W}/backups")" ]] || bad "leftovers"
  ((CODE != 0)) || bad "exit status 0"
}
# A file without its last newline in REPLY, empty when it is not there.
slurp() {
  REPLY=""
  [[ ! -f "$1" ]] || IFS= read -r -d '' REPLY <"$1"
  REPLY="${REPLY%$'\n'}"
}
# PBO runs, one version, with the database of that version, and nothing pends.
consistent() { # [version expected]
  local version db running unit expected="seed"
  slurp "${W}/opt/pbo/VERSION"; version="${REPLY}"
  slurp "${W}/db/pbo"; db="${REPLY//$'\n'/ } "
  slurp "${W}/running"; running="${REPLY}"
  slurp "${W}/systemd/pbo.service"; unit="${REPLY}"
  [[ -z "${1:-}" || "${version}" == "$1" ]] || bad "version ${version}, expected $1"
  [[ -n "${version}" && "${running}" == "${version}" ]] || bad "running: ${running:-nothing}, installed: ${version:-nothing}"
  case "${version}" in
    v1.0.0) [[ "${db}" == "${expected} "* && "${db}" != *migrated* ]] || bad "database of v1.0.0: ${db}" ;;
    *) [[ "${db}" == "${expected} "*migrated* && "${db}" != *migrated*migrated* ]] || bad "database of ${version}: ${db}" ;;
  esac
  [[ -x "${W}/opt/pbo/.venv/bin/python" ]] || bad "no Python environment"
  [[ ! -e "${W}/update/state" && ! -e "${W}/update/hold" ]] || bad "an update still pends"
  [[ "${unit}" == *"--port 8443 "* ]] || bad "the port was lost"
}

cases_checks() {
  CASE=success; setup s; runner; update
  consistent v1.1.0; status_is success ""
  [[ -e "${W}/closed" && -e "${W}/sbin/pbo-update" && -e "${W}/systemd/pbo-update.path" && -e "${W}/etc/update.conf" ]] || bad "units or gate missing"
  grep -q written-before-stop "${W}"/backups/*.dump || bad "the database was saved before the stop"
  grep -q "database backed up" "${W}/update/update.log" || bad "empty journal"
  update; status_is up_to_date; says "already up to date"; ((CODE == 0)) || bad "exit ${CODE}"

  CASE=checksum-missing; setup s; runner; rm "${W}"/releases/v1.1.0/*.sha256; update; untouched; status_is failed checksum_missing
  CASE=checksum-wrong; setup s; runner; echo "$(printf 0%.0s {1..64})  x" >"${W}/releases/v1.1.0/pbo-1.1.0.tar.gz.sha256"; update; untouched; status_is failed checksum_mismatch
  CASE=checksum-empty; setup s; runner; : >"${W}/releases/v1.1.0/pbo-1.1.0.tar.gz.sha256"; update; untouched; status_is failed checksum_mismatch
  CASE=asset-missing; setup s; runner; rm "${W}"/releases/v1.1.0/*.tar.gz; update; untouched; status_is failed download_failed
  CASE=no-room; setup s; runner; echo 1000 >"${W}/free"; update; untouched; status_is failed no_space; says "not enough room"
  CASE=busy; setup s; runner; : >"${W}/busy"; update; untouched; status_is failed busy; says "A backup is running"
  CASE=busy-forced; update --force; untouched; status_is failed busy
  CASE=busy-accepted; update --even-if-busy; consistent v1.1.0

  CASE=busy-at-the-last-moment; setup s; runner
  # A backup starts during the download.
  sed -i 's/^  STEP="close"/  : >"${W}\/busy"; STEP="close"/' "${W}/opt/pbo.runner"
  update; untouched; status_is failed busy

}

cases_versions() {
  CASE=older; setup s; runner; release v0.9.0; list v0.9.0; update --force; untouched; status_is failed downgrade
  CASE=older-schema; setup s; runner; echo 'revision = "0000"' >"${T}/other"; mkdir "${W}/tree"; code "${W}/tree/x" v1.1.0
  mv "${T}/other" "${W}/tree/x/apps/api/app/db/migrations/versions/0001.py"; mkdir -p "${W}/tree/x/apps/web/dist"; : >"${W}/tree/x/apps/web/dist/index.html"
  tar -C "${W}/tree" -czf "${W}/x.tgz" x; update --tarball "${W}/x.tgz"; untouched; status_is failed downgrade
  CASE=older-accepted; setup s; runner; release v0.9.0; list v0.9.0; update --allow-downgrade; consistent v0.9.0

  CASE=channel-stable; setup s; runner; release v1.2.0-beta.10; list v1.2.0-beta.2 v1.2.0-beta.10 v1.1.0; update; consistent v1.1.0
  CASE=channel-beta; setup s; runner; echo beta >"${W}/channel"; release v1.2.0-beta.10; list v1.2.0-beta.2 v1.2.0-beta.10 v1.1.0; update; consistent v1.2.0-beta.10
  CASE=channel-forged; setup s; runner; echo "beta; rm -rf /" >"${W}/channel"; list v1.2.0-beta.2 v1.1.0; update; consistent v1.1.0

  CASE=double; setup s; runner
  if [[ -e "${T}/bin/flock" ]]; then : >"${W}/locked"; update; else
    flock "${W}/update/lock" -c 'sleep 30' & sleep 1
    OUT="$(PATH="${T}/bin:${PATH}" bash -c 'source "${PBO_DIR}.runner"; pbo_require_root() { :; }; pbo_update_main' 2>&1)"; CODE=$?
    kill %1; pkill -P $! 2>/dev/null; wait 2>/dev/null
  fi
  untouched; says "another update is already running"; [[ ! -e "${W}/update/status.json" ]] || bad "the status of the other update was replaced"

}

cases_rollback() {
  CASE=bad-migration; setup s; runner; release v1.2.0-badmigration; echo beta >"${W}/channel"; list v1.2.0-badmigration; update; consistent v1.0.0; status_is rolled_back migrate_failed
  [[ ! -e "${W}/db/pbo_restore" && ! -e "${W}/db/pbo_replaced" ]] || bad "a database is left"
  [[ "$(grep -c "putting v1.0.0 back" <<<"${OUT}")" == 1 ]] || bad "not one rollback"
  CASE=does-not-start; setup s; runner; release v1.2.0-broken; echo beta >"${W}/channel"; list v1.2.0-broken; update; consistent v1.0.0; status_is rolled_back not_healthy

  CASE=restore-fails; setup s; runner; release v1.2.0-broken; echo beta >"${W}/channel"; list v1.2.0-broken; : >"${W}/restore-broken"; update
  status_is rollback_failed database_not_restored
  grep -q migrated "${W}/db/pbo" || bad "the database was dropped before a complete copy existed"
  rm "${W}/restore-broken"; update --recover; consistent v1.0.0; status_is rolled_back interrupted

  CASE=stopped; setup s; runner # systemctl stop pbo-update.service in the middle
  sed -i 's/^  pbo_run_migrations$/  pbo_run_migrations; kill -TERM $$/' "${W}/opt/pbo.runner"
  update; consistent v1.0.0; status_is rolled_back migrate_failed
}

cases_request() {
  # The request of the web UI: a signal, whatever it is, and no option is kept.
  CASE=request; setup s; runner; printf '%s\n' '--ref v0.1.0' >"${W}/data/update-request"; update --requested --ref v0.1.0 --even-if-busy
  consistent v1.1.0; [[ ! -e "${W}/data/update-request" ]] || bad "the request is still there"
  CASE=request-directory; setup s; runner; mkdir -p "${W}/data/update-request/x"; update --requested; consistent v1.1.0; [[ ! -e "${W}/data/update-request" ]] || bad "the request is still there"
  CASE=request-link; setup s; runner; mkdir "${W}/victim"; : >"${W}/victim/file"
  if ln -s "${W}/victim" "${W}/data/update-request" 2>/dev/null && [[ -L "${W}/data/update-request" ]]; then
    update --requested; consistent v1.1.0; [[ -e "${W}/victim/file" && ! -e "${W}/data/update-request" ]] || bad "the link was followed"
  fi

  CASE=conf; setup s; runner; printf '# x\nREPO=me/fork\nRELEASES_URL=http://127.0.0.1:9/pbo/\n' >"${W}/etc/update.conf"; chmod 644 "${W}/etc/update.conf"; update --requested; consistent v1.1.0
  grep -q "curl.* http://127.0.0.1:9/pbo/releases" "${W}/calls" || bad "RELEASES_URL not used"
  CASE=conf-injection; setup s; runner; printf 'REPO=$(touch %s/owned)/x\n' "${W}" >"${W}/etc/update.conf"; chmod 644 "${W}/etc/update.conf"; update; [[ ! -e "${W}/owned" ]] || bad "executed"; ((CODE != 0)) || bad "accepted"
}

# Every call of an update, one at a time. $1/$2: which part.
sweep() { # fail | cut
  local kind="$1" part="${2:-0}" parts="${3:-1}" total at mode modes=(fail) done_calls=0 calls
  [[ "${kind}" == fail ]] || modes=(before after)
  setup "sweep${part}"; runner; update; slurp "${W}/count"; total="${REPLY}"
  for ((at = 1 + part; at <= total; at += parts)); do
    for mode in "${modes[@]}"; do
      CASE="${mode} call ${at}/${total}"
      setup "sweep${part}"; runner
      AT="${at}" MODE="${mode}" update
      mapfile -t calls <"${W}/calls"
      CASE+=" (${calls[at - 1]:0:90})"
      if [[ "${kind}" == fail ]]; then
        # Failed once the new version ran: only the end of the work is missing.
        if [[ -e "${W}/update/state" ]]; then
          [[ "$(cat "${W}/running")" == v1.1.0 && ${CODE} -ne 0 ]] || bad "an update still pends"
          update --recover
          consistent v1.1.0
          done_calls=$((done_calls + 1))
          continue
        fi
        consistent
        [[ "$(cat "${W}/opt/pbo/VERSION")" == v1.1.0 || ${CODE} -ne 0 ]] || bad "failed without saying it"
      else
        [[ -e "${W}/cut" ]] || bad "not cut"
        # The machine starts again: PBO by itself unless held, then the recovery.
        rm -f "${W}/running"
        PATH="${T}/bin:${PATH}" AT=0 systemctl start pbo.service
        slurp "${W}/running"
        if [[ "${REPLY}" == v1.1.0 ]]; then
          slurp "${W}/db/pbo"
          [[ "${REPLY}" == *migrated* ]] || bad "started half updated"
        fi
        update --recover
        consistent
        OUT="" update
        consistent v1.1.0
      fi
      done_calls=$((done_calls + 1))
    done
  done
  echo "sweep ${kind} ${part}/${parts}: ${done_calls} runs, ${total} calls in an update"
}

case "${OSTYPE} ${1:-all}" in
  msys*\ all | msys*\ fail | msys*\ cut | cygwin*\ all | cygwin*\ fail | cygwin*\ cut)
    echo "The sweeps start too many processes for Windows: run them on Linux, or in a container." >&2
    exit 2
    ;;
esac

case "${1:-all}" in
  checks | versions | rollback | request) "cases_$1" ;;
  fail | cut) sweep "$@" ;;
  all)
    # Side by side, four at most, each in its own directory.
    running=0
    finished() { wait -n || FAILURES=$((FAILURES + 1)); running=$((running - 1)); }
    for part in checks versions rollback request "fail 0 3" "fail 1 3" "fail 2 3" "cut 0 4" "cut 1 4" "cut 2 4" "cut 3 4"; do
      ((running < 4)) || finished
      # shellcheck disable=SC2086
      bash "${BASH_SOURCE[0]}" ${part} &
      running=$((running + 1))
    done
    while ((running)); do finished; done
    ;;
esac
((FAILURES == 0)) || { echo "${FAILURES} failure(s)"; exit 1; }
echo "update tests (${*:-all}): OK"
