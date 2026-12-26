#!/usr/bin/env bash
# What .github/workflows/release.yml publishes for a tag, in one place so that it can be
# tested without publishing anything (scripts/ci/test-release.sh).
#   release.sh check   v1.2.3               the tag is a version, its notes are written
#   release.sh notes   v1.2.3               its section of CHANGELOG.md
#   release.sh files   v1.2.3               the names of the published files
#   release.sh build   v1.2.3 <dist> <out>  those files, from the commit checked out
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CHANGELOG="${CHANGELOG:-${ROOT}/CHANGELOG.md}"

# Only for development: not in the archive that is installed. Sorted out here and not
# with `export-ignore`, which would also change the archive of a commit on GitHub (the
# end-to-end bench downloads it, docs/E2E.md).
NOT_INSTALLED=(
  .codex .github AGENTS.md CLAUDE.md CONTRIBUTING.md ROADMAP.md
  apps/agent/tests apps/api/tests apps/web/tests apps/web/demo
  docs/assets docs/design
  scripts/ci scripts/community scripts/dev scripts/e2e
)

die() { echo "ERROR $*" >&2; exit 1; }

# The section "## <version>" of the changelog. GitHub shows every line break of a
# release: the lines cut at 90 characters are joined again.
notes() {
  awk -v version="${1#v}" '
    { sub(/\r$/, "") }
    /^## / { inside = ($2 == version); next }
    !inside { next }
    /^[[:space:]]*$/ { if (line != "") print line; line = ""; blank = 1; next }
    {
      starts = ($0 ~ /^(#|[[:space:]]*[-*] )/)
      if (line != "" && !starts && line !~ /^#/) { sub(/^[[:space:]]+/, ""); line = line " " $0; next }
      if (line != "") print line
      if (blank && written) print ""
      line = $0; blank = 0; written = 1
    }
    END { if (line != "") print line }
  ' "${CHANGELOG}"
}

check() {
  [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$ ]] || die "$1 is not a version (v1.2.3 or v1.2.3-beta.1)"
  # A title alone says nothing.
  [[ -n "$(notes "$1" | grep -vE '^(#|[[:space:]]*$)' || true)" ]] || die "CHANGELOG.md says nothing about ${1#v}: write its section first"
}

files() {
  local archive="pbo-${1#v}.tar.gz"
  printf '%s\n' "${archive}" "${archive}.sha256" pbo-install.sh
}

build() {
  local tag="$1" dist="$2" out="$3" name="pbo-${1#v}" work path exclude=()
  [[ -f "${dist}/index.html" ]] || die "${dist} holds no built web UI"
  for path in "${NOT_INSTALLED[@]}"; do
    # A name that no longer exists would hide a file that is now published.
    [[ -e "${ROOT}/${path}" ]] || die "${path} is not in the repository any more: update NOT_INSTALLED"
    exclude+=(":(exclude)${path}")
  done
  work="$(mktemp -d)"
  mkdir -p "${work}/${name}" "${out}"
  git -C "${ROOT}" archive --format=tar HEAD -- . "${exclude[@]}" | tar -x -C "${work}/${name}"
  cp -R "${dist}" "${work}/${name}/apps/web/dist"
  echo "${tag}" >"${work}/${name}/VERSION"
  tar -C "${work}" --owner=0 --group=0 --sort=name -czf "${out}/${name}.tar.gz" "${name}"
  (cd "${out}" && sha256sum "${name}.tar.gz" >"${name}.tar.gz.sha256")
  cp "${work}/${name}/scripts/install/pbo-install.sh" "${out}/pbo-install.sh"
  rm -rf "${work}"
}

command="${1:-}"
shift || true
case "${command}:$#" in
  check:1) check "$1" ;;
  notes:1) check "$1"; notes "$1" ;;
  files:1) files "$1" ;;
  build:3) check "$1"; build "$@" ;;
  *) die "usage: release.sh check|notes|files <tag>, or build <tag> <dist> <out>" ;;
esac
