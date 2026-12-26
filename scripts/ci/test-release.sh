#!/usr/bin/env bash
# Tests of scripts/ci/release.sh: nothing is published.
#   bash scripts/ci/test-release.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RELEASE="${ROOT}/scripts/ci/release.sh"
T="$(mktemp -d)"
trap 'rm -rf "${T:?}"' EXIT
FAILURES=0

bad() { echo "FAIL: $*"; FAILURES=$((FAILURES + 1)); }
accepts() { CHANGELOG="${T}/CHANGELOG.md" bash "${RELEASE}" check "$1" >/dev/null 2>&1 || bad "$1 refused"; }
refuses() { ! CHANGELOG="${T}/CHANGELOG.md" bash "${RELEASE}" check "$1" >/dev/null 2>&1 || bad "$1 accepted"; }

# --- Notes ------------------------------------------------------------------------------

cat >"${T}/CHANGELOG.md" <<'EOF'
# Changelog

## Unreleased

## 1.2.0

### Added

- A long line that is cut
  in two.
  - Below it.
- Another one.

A paragraph
in two lines.

## 1.2.0-beta.1

- First preview.

## 1.1.0

### Added

## 1.0.0
EOF
cat >"${T}/expected" <<'EOF'
### Added

- A long line that is cut in two.
  - Below it.
- Another one.

A paragraph in two lines.
EOF
CHANGELOG="${T}/CHANGELOG.md" bash "${RELEASE}" notes v1.2.0 >"${T}/notes"
diff "${T}/expected" "${T}/notes" || bad "notes of v1.2.0"
[[ "$(CHANGELOG="${T}/CHANGELOG.md" bash "${RELEASE}" notes v1.2.0-beta.1)" == "- First preview." ]] || bad "notes of the preview"

accepts v1.2.0
accepts v1.2.0-beta.1
refuses v1.1.0      # a title and nothing below
refuses v1.0.0      # empty
refuses v1.3.0      # missing
refuses v1.2        # not a version
refuses vUnreleased
refuses 1.2.0

# --- Files ------------------------------------------------------------------------------

mkdir "${T}/dist"
echo built >"${T}/dist/index.html"
# The commit checked out, with a changelog that always has this version.
if CHANGELOG="${T}/CHANGELOG.md" bash "${RELEASE}" build v1.2.0 "${T}/dist" "${T}/out"; then
  [[ "$(ls "${T}/out")" == "$(bash "${RELEASE}" files v1.2.0 | LC_ALL=C sort)" ]] || bad "files built: $(ls "${T}/out")"
  (cd "${T}/out" && sha256sum -c --quiet pbo-1.2.0.tar.gz.sha256) || bad "checksum"
  tar -tzf "${T}/out/pbo-1.2.0.tar.gz" >"${T}/list"
  for path in VERSION LICENSE README.md CHANGELOG.md docs/PERMISSIONS.md docs/INSTALLATION.md apps/web/dist/index.html \
    apps/api/pyproject.toml apps/api/app/main.py apps/api/app/agent_install/install.sh apps/api/app/db/migrations/env.py \
    apps/agent/pyproject.toml apps/agent/README.md apps/agent/src/agent/main.py scripts/install/pbo-install.sh scripts/install/pbo-update.sh; do
    grep -qxF "pbo-1.2.0/${path}" "${T}/list" || bad "missing in the archive: ${path}"
  done
  ! grep -E '/(\.codex|\.github|AGENTS\.md|CLAUDE\.md|tests|mockups[^/]*|screens|e2e)(/|$)' "${T}/list" || bad "only for development, but in the archive"
  mkdir "${T}/archive"
  tar -xzf "${T}/out/pbo-1.2.0.tar.gz" -C "${T}/archive" --strip-components=1
  [[ "$(cat "${T}/archive/VERSION")" == "v1.2.0" ]] || bad "VERSION"
  cmp "${T}/out/pbo-install.sh" "${T}/archive/scripts/install/pbo-install.sh" || bad "pbo-install.sh is not the one of the archive"
  # The address pbo-install.sh and `update` build themselves.
  # shellcheck source=../install/pbo-install.sh
  url="$(source "${ROOT}/scripts/install/pbo-install.sh" && pbo_asset_url v1.2.0)"
  [[ -f "${T}/out/${url##*/}" ]] || bad "the installer asks for ${url##*/}"
else
  bad "build"
fi

((FAILURES == 0)) || { echo "${FAILURES} failure(s)"; exit 1; }
echo "release tests: OK"
