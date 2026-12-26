# Contributing

Bug reports, ideas and pull requests are welcome. For a large change, open an issue
first, so that we agree before you write it. For a vulnerability, see
[SECURITY.md](SECURITY.md).

## What is where

| Folder | Contents |
| --- | --- |
| `apps/api` | the server: FastAPI, PostgreSQL, Alembic migrations |
| `apps/web` | the interface: React, TypeScript, Vite |
| `apps/agent` | the agent that runs as root on the Proxmox host |
| `scripts/install` | the installer and the `update` command |
| `scripts/ci` | the checks of the scripts, the documentation and the release |
| `scripts/e2e` | the end-to-end test, on a test Proxmox host only ([E2E.md](docs/E2E.md)) |
| `docs` | the documentation |
| `infra/docker` | the former Docker installation ([guide](docs/INSTALLATION_DOCKER_LEGACY.md)) |

[Architecture](docs/architecture.md) explains how the parts work together, and
[AGENTS.md](AGENTS.md) holds the detailed rules of the code.

## Run it on your computer

You need Python 3.11 or later and Node.js 22.18 or later. In a first terminal:

```bash
cd apps/api
python3 -m venv .venv
.venv/bin/pip install -e . pytest httpx ruff
export AUTH_SECRET_KEY="$(openssl rand -hex 32)"
export DATABASE_URL="sqlite:///./dev.db"
export DEV_SEED=true
.venv/bin/uvicorn app.main:app --reload --port 8000
```

In a second one:

```bash
cd apps/web
npm ci
npm run dev
```

Open <http://localhost:5173>. Without a Proxmox host, you see the demo data of
`DEV_SEED`; the disks need the agent.

To work on the interface only, no API is needed: `npm run demo` in `apps/web` shows it with
fictitious data. Open <http://localhost:5174/demo> and choose a situation (a backup in
progress, no disk yet, 60 machines, with PBS…).

## Before a pull request

```bash
(cd apps/api && .venv/bin/python -m pytest -q)
(cd apps/agent && python3 -m pytest -q)       # in an environment with: pip install -e . pytest httpx
(cd apps/web && npm run build && npm test)
ruff check --isolated --select E4,E7,E9,F apps
python3 scripts/ci/check-docs.py
```

GitHub runs the same checks, and more, on each push.

- Every text of the interface exists in English and in French, in simple words.
- A change of the database is a new Alembic migration.
- What writes to a disk has guards. Do not relax one without a test that shows why.
- Add a line to "Unreleased" in [CHANGELOG.md](CHANGELOG.md) when the user sees the change.
- Never put a real token, address, serial number or journal in the repository.

## Publish a version

1. In `CHANGELOG.md`, move "Unreleased" to a section `## <version>`. Its text becomes the
   notes that PBO shows before an update (4000 characters at most).
2. Put the new version in the commands of `README.md` and `docs/INSTALLATION.md`.
   `python3 scripts/ci/check-docs.py` says if one was missed.
3. Push a tag `v<version>`. The release workflow runs all the checks again, then
   publishes the archive, its checksum and `pbo-install.sh`. A version with a suffix,
   such as `1.0.0-beta.1`, is published as a preview.
