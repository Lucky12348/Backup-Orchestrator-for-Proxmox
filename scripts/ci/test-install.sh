#!/usr/bin/env bash
# Tests of scripts/install/pbo-install.sh: which version is installed, and on which
# channel PBO starts. Nothing is installed: GitHub is a file, the system is not touched.
#   bash scripts/ci/test-install.sh
# shellcheck disable=SC2329  # the stubs are called by the sourced installer
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="${ROOT}/scripts/install/pbo-install.sh"
T="$(mktemp -d)"
trap 'rm -rf "${T:?}"' EXIT
FAILURES=0
PYTHON="$(command -v python3 || command -v python)"
# On Windows, `python3` may be the empty command of the store.
"${PYTHON}" -c '' 2>/dev/null || PYTHON="$(command -v python)"
unset PBO_CHANNEL PBO_BACKUP_MODE PBO_REPO PBO_RELEASES_URL

bad() { echo "FAIL [${CASE}]: $*"; FAILURES=$((FAILURES + 1)); printf '%s\n' "${OUT:-}"; }
says() { [[ "${OUT}" == *"$1"* ]] || bad "not said: $1"; }

list() { # tag…, a tag with a suffix is a preview
  local tag sep=""
  {
    printf '['
    for tag in "$@"; do
      printf '%s{"tag_name": "%s", "draft": false, "prerelease": %s}' "${sep}" "${tag}" "$([[ "${tag}" == *-* ]] && echo true || echo false)"
      sep=", "
    done
    printf ']'
  } >"${T}/list.json"
}

# The installation stops once its version is known; the environment file is written.
install() { # [NAME=value…] -- options…
  local env=()
  while [[ "$1" != -- ]]; do env+=("$1"); shift; done
  shift
  rm -rf "${T:?}/etc" "${T}/chosen"
  # shellcheck disable=SC2016  # expanded by the inner shell
  OUT="$(cd "${T}" && env ${env[@]+"${env[@]}"} T="${T}" SCRIPT="${SCRIPT}" PYTHON="${PYTHON}" PBO_ETC="${T}/etc" PBO_SYSTEMD_DIR="${T}" PBO_DIR="${T}/opt" bash -c '
    source "${SCRIPT}"
    curl() { [[ -f "${T}/list.json" ]] && cat "${T}/list.json"; }
    python3() { "${PYTHON}" "$@"; }
    pbo_require_root() { :; }
    pbo_require_debian() { :; }
    pbo_install_packages() { :; }
    pbo_fetch_source() {
      echo "${PBO_REF:-none} ${PBO_RELEASE}" >"${T}/chosen"
      PBO_NEW_DATABASE_URL=x
      pbo_write_env
      exit 0
    }
    pbo_install_main "$@"' "pbo-install.sh" "$@" 2>&1)"
  CODE=$?
  CHOSEN="$(cat "${T}/chosen" 2>/dev/null)"
}
installs() { # version release(1|0) [channel written]
  ((CODE == 0)) || bad "exit ${CODE}"
  [[ "${CHOSEN}" == "$1 $2" ]] || bad "chosen: ${CHOSEN:-nothing}, expected $1 $2"
  [[ "$(sed -n 's/^PBO_CHANNEL=//p' "${T}/etc/pbo.env" 2>/dev/null)" == "${3:-}" ]] || bad "channel written, expected '${3:-none}'"
}
refused() {
  ((CODE != 0)) || bad "accepted"
  [[ -z "${CHOSEN}" && ! -e "${T}/etc/pbo.env" ]] || bad "something was installed: ${CHOSEN}"
}

CASE=same-choice OUT=""
# shellcheck source=../install/pbo-install.sh
[[ "$(source "${SCRIPT}" && pbo_versions_py | tr -d '\r')" == "$(tr -d '\r' <"${ROOT}/apps/api/app/core/versions.py")" ]] ||
  bad "the copy in pbo-install.sh is not apps/api/app/core/versions.py any more"

list v1.1.0-beta.2 v1.1.0-beta.10 v1.0.0 v0.9.0
CASE=stable; install --; installs v1.0.0 1
CASE=stable-named; install -- --channel stable; installs v1.0.0 1 stable
CASE=beta; install -- --channel beta; installs v1.1.0-beta.10 1 beta
CASE=beta-variable; install PBO_CHANNEL=beta --; installs v1.1.0-beta.10 1 beta
CASE=option-wins; install PBO_CHANNEL=beta -- --channel stable; installs v1.0.0 1 stable
CASE=ref; install -- --ref main --channel beta; installs main 0 beta

list v1.0.0-beta.1
CASE=only-a-beta; install --; refused
says "no stable release"; says "v1.0.0-beta.1"; says "  bash pbo-install.sh --channel beta"
CASE=only-a-beta-options; install PBO_BACKUP_MODE=direct -- --port 8443 --channel stable; refused
says "  PBO_BACKUP_MODE=direct bash pbo-install.sh --port 8443 --channel stable --channel beta"
CASE=only-a-beta-accepted; install -- --port 8443 --channel stable --channel beta; installs v1.0.0-beta.1 1 beta

list
CASE=nothing; install --; refused; says "no GitHub release found"
CASE=nothing-beta; install -- --channel beta; refused; says "no GitHub release found"
rm "${T}/list.json"
CASE=no-answer; install --; refused; says "cannot be read"
for channel in nightly "" "beta x"; do
  CASE="channel '${channel}'"; install -- --channel "${channel}"; [[ -z "${channel}" ]] || { refused; says "must be stable or beta"; }
done
CASE=no-value; install -- --channel; refused; says "must be stable or beta"

((FAILURES == 0)) || { echo "${FAILURES} failure(s)"; exit 1; }
echo "install tests: OK"
