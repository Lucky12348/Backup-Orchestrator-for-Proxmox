# community-scripts drafts (not tested)

Drafts for a submission to [community-scripts](https://community-scripts.org/).
New scripts go to **DevScripts** first (`community-scripts/DevScripts`, see its
CONTRIBUTING.md); maintainers then promote them to ProxmoxVE.

| File here | Target in DevScripts |
|---|---|
| `ct/pbo.sh` | `ct/pbo.sh` |
| `install/pbo-install.sh` | `install/pbo-install.sh` |
| `frontend/public/json/pbo.json` | `json/pbo.json` (DevScripts keeps one JSON per script under `json/`; metadata ends up on the website) |

Based on the conventions observed on 2026-11-15 (`ct/paperless-ngx.sh`,
`install/paperless-ngx-install.sh`, `json/gopeed.json`). Helper signatures
(`check_for_gh_release`, `fetch_and_deploy_gh_release`, `setup_postgresql`,
`setup_postgresql_db`) were taken from their call sites and the
community-scripts/core `lib/*.func` headers, not exercised.

To check before submitting:

- `categories`: id from DevScripts `json/metadata.json` (7 assumed for
  "Backup & Recovery" — verify).
- `logo`: a dedicated icon (selfh.st) instead of the generic Proxmox one.
- The release asset `pbo-<version>.tar.gz` (see `.github/workflows/release.yml`)
  must exist: `fetch_and_deploy_gh_release ... "prebuild"` downloads it.
- **Previews**: `fetch_and_deploy_gh_release` with `latest` ignores them (read in
  `lib/forge.func` of community-scripts/core). While there is only a beta, this script
  finds nothing. `var_appversion=v1.0.0-beta.1` on the Proxmox host pins the exact tag;
  the installer then writes `PBO_CHANNEL=beta`, so that PBO starts on that channel.
- `update_script` runs the updater shipped with PBO
  (`/usr/local/bin/pbo-update`), so both installs have the same guarantees:
  mandatory checksum, room checked first, one update at a time, never during a
  backup, automatic rollback, restart after a power cut. The unit of the service
  is also written by the shipped functions. Nothing is duplicated.
- What differs from the reference install: `/usr/bin/update` stays the file of
  community-scripts, which downloads their `ct/pbo.sh` and then calls
  `pbo-update`; the packages of the system are updated by their helpers.
- To discuss with their maintainers: their guide (`AGENTS.md` of DevScripts, read
  on 2026-12-26) asks for their own helpers (`fetch_and_deploy_gh_release`,
  `create_backup`), no service user and no script run from another one. These
  helpers have no database rollback, and the "Update" button needs the `pbo`
  user: PBO keeps its own updater. They may refuse it.
