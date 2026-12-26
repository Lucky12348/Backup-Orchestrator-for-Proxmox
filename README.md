<p align="center">
  <img src="docs/assets/beautyfullImage.png" alt="Proxmox Backup Orchestrator presentation logo" width="720">
</p>

# Proxmox Backup Orchestrator

Proxmox Backup Orchestrator (PBO) copies the VMs and containers of a small Proxmox VE host to USB disks that you rotate and keep elsewhere. It works with or without Proxmox Backup Server (PBS). The web UI and the API run in a container; what needs root on the Proxmox host goes through a small agent.

## Install

In a Debian 13 LXC (unprivileged, nesting on), as root:

```bash
curl -fsSLO https://raw.githubusercontent.com/Lucky12348/Backup-Orchestrator-for-Proxmox/main/scripts/install/pbo-install.sh
bash pbo-install.sh
```

Open `https://<lxc-ip>` and follow the setup wizard: admin account, **with or
without PBS**, host agent (two commands to run on the Proxmox host), then Proxmox
VE (and PBS) are connected for you — no API token to create or copy
([permissions](docs/PERMISSIONS.md)). The last step checks everything. Update from Settings › About, or with `update` inside the LXC. Full guide:
[docs/INSTALLATION.md](docs/INSTALLATION.md). The Docker Compose app VM is the
legacy path ([docs/INSTALLATION_DOCKER_LEGACY.md](docs/INSTALLATION_DOCKER_LEGACY.md)).

## With or without PBS

| | Without PBS | With PBS |
| --- | --- | --- |
| Needs | nothing else | PBS 3.3 or later, already installed in a VM of the host |
| Each backup | a complete copy of the machine | only what changed since the last one |
| Room on the disk | more: every version is complete | less: identical data is kept once |
| Reading the disk without PBO | any Proxmox host | a PBS server |
| Encryption of the disk | offered by PBO (LUKS2, on by default) | not done by PBO |
| To maintain | PBO | PBO and a PBS server |

No PBS today and a few machines: choose **without PBS**. PBS already runs, or you
want many versions of large machines: choose **with PBS**. The choice is made in the
wizard and is final once it is finished. The full comparison is in
[INSTALLATION.md](docs/INSTALLATION.md#with-or-without-pbs).

## What It Does

Without PBS, the disk stays on the Proxmox host: PBO prepares it, has Proxmox write
each backup on it (`vzdump`), reads the copies back, removes the old ones, ejects the
disk, and restores whole machines ([direct mode](docs/DIRECT_MODE.md)).

With PBS, the project coordinates a focused removable-media workflow:

1. Detect an eligible external disk on the Proxmox host.
2. Pass that USB device through to the PBS VM.
3. Prepare or reuse a PBS datastore on the external media.
4. Sync backups from the main PBS datastore to the removable datastore.
5. Safely eject the disk by unmounting it on PBS and removing USB passthrough.

The same control plane also covers inventory sync, backup visibility, planning, notifications, and maintenance operations around that workflow.

## Architecture

```text
Browser
  |
  v
LXC "pbo" (Debian 13): web UI + API + PostgreSQL, https://<lxc-ip>
  |
  | HTTPS, pinned certificates, one token per agent
  v
Proxmox host root agent (:8090)
  - disk discovery, SMART
  - without PBS: prepares, mounts, verifies and ejects the disk
  - with PBS: passes the USB disk to the PBS VM
  |
  | with PBS only: USB passthrough
  v
PBS VM, driven through its REST API (no agent needed)
```

Operationally important defaults:

- Web UI + API (same origin): `443` in the LXC, `8000` in the legacy Docker app VM
- Vite dev server (local development only): `5173`
- Proxmox host agent: `8090`
- PBS agent (legacy installations only): `8091`

Agent ports are intended to be tightly firewalled. PBO should be the only machine allowed to reach them, and every call is additionally protected with `X-Agent-Token`.

## Repository Map

- `apps/api`: FastAPI backend, database models, schemas, routes, orchestration services, auth.
- `apps/web`: React + Vite frontend for dashboards, disks, planning, integrations, notifications, settings, and activity views.
- `apps/agent`: root-capable Python agent used on both the Proxmox host and PBS VM.
- `infra/docker`: Dockerfiles and the main `docker-compose.yml` used by the app VM.
- `infra/scripts`: bootstrap helpers for local setup.
- `docs`: production-oriented runbooks and architecture/operations documentation.
- `scripts`: small local utilities such as admin password hash generation.
- `packages`: reserved shared package area; currently lightweight compared with the app directories.

## Main Workflows

### External backup workflow (with PBS)

1. The API receives an operator action from the web UI.
2. The API coordinates the Proxmox host agent to inspect the selected disk and manage USB passthrough.
3. The API coordinates the PBS agent to prepare or reuse the target datastore.
4. The PBS agent runs the export/sync boundary and reports progress back to the API.
5. The UI reads persisted activity and run state from Postgres.

### Safe eject workflow (with PBS)

1. The API asks the PBS agent to unmount and clean up the dedicated datastore.
2. The API asks the Proxmox host agent to detach the USB device from the PBS VM.
3. The UI exposes the disk as safe to unplug.

### Updates

LXC: Settings › About, or `update` inside the container. Host agent: automatic self-update. Legacy
Docker app VM: `git pull` + `docker compose … up --build` by hand. The old
in-app "git pull" update center was removed in Phase 5j (see
[docs/MAINTENANCE.md](docs/MAINTENANCE.md)).

### Notifications

One engine on Apprise: ntfy, Gotify, Discord, Telegram, SMTP e-mail, JSON
webhooks or any Apprise URL, several channels, per-channel events, level,
quiet hours and daily summary, retries and a sending journal (see
[docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md)).

## Local Development

The repository is structured as a monorepo, but app setup is still mostly per-application.

### API

```powershell
cd apps/api
py -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Web

```powershell
cd apps/web
npm install
npm run dev
```

### App stack with Docker Compose (legacy)

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infra/docker/docker-compose.yml up --build
```

`--env-file .env` is required, not optional: without it, Compose resolves the
`${VAR}` references inside `docker-compose.yml`'s `environment:` block against
its own default env-file lookup (next to the compose file, i.e.
`infra/docker/.env`, which doesn't exist) instead of the real `.env` at the
repo root — silently blanking out bootstrap settings
even though `env_file: ../../.env` loaded them correctly one line earlier.

### Generate the admin password hash

```powershell
py scripts/generate_password_hash.py
```

Fresh installs do not need it: the administrator is created on the first-run screen. The script is only for pre-seeding a legacy `AUTH_PASSWORD_HASH`, imported once into the `users` table on first start; it prints a Compose-safe line, keep the doubled `$` characters intact when copying into `.env`.

## Production And Operations Docs

- [Installation](docs/INSTALLATION.md) (LXC + setup wizard) — [API permissions](docs/PERMISSIONS.md) — [legacy Docker](docs/INSTALLATION_DOCKER_LEGACY.md)
- [Operations](docs/OPERATIONS.md)
- [Maintenance](docs/MAINTENANCE.md)
- [Security](docs/SECURITY.md)
- [Disaster Recovery](docs/DISASTER_RECOVERY.md)
- [Protection Management](docs/PROTECTION.md)
- [Restore](docs/RESTORE.md)
- [Notifications](docs/NOTIFICATIONS.md)
- [Planning](docs/PLANNING.md)
- [Architecture Notes](docs/architecture.md)
- [Direct mode, without PBS](docs/DIRECT_MODE.md)
- [End-to-end bench of the direct mode](docs/E2E.md) (for developers)

## Safety Notes

- Dedicated PBS datastore preparation can format the selected disk. Treat it as destructive until proven otherwise.
- Do not expose ports `8090` or `8091` broadly. Restrict them to the app VM or localhost as appropriate.
- Never commit `.env` or agent environment files. Shared tokens and API secrets are the trust boundary for privileged actions.
- Bcrypt hashes in Docker Compose env files must escape `$` as `$$`, or the API may receive a truncated hash and reject login.
- The agents execute host-local commands such as mount, partition, QEMU USB attach/detach, and `proxmox-backup-manager`. Read the relevant docs before changing those paths.

## Current Constraints

- The product is intentionally single-user and admin-driven.
- The backup flow is specialized for removable disks, not a generic backup orchestrator.
- Real privileged operations depend on the host and PBS agents running with root-level capabilities.
- With a legacy PBS agent, the export depends on `proxmox-backup-manager` on the PBS host.
- Some monorepo convenience targets in `Makefile` are placeholders; the most reliable commands remain the per-app ones and Docker Compose.

## Agent Onboarding

**[`AGENTS.md`](AGENTS.md)** is the primary, tool-agnostic onboarding file for any
AI coding agent (Claude Code, Codex, Cursor, Copilot, etc.). Read it first — it
covers architecture, repo map, entrypoints, sensitive workflows, local dev
commands, testing status, and the hard rule that agents must never commit or
push on their own initiative.

Repo-local Codex skills also live under `.codex/skills` for tools that support
Codex-style skills, mirroring the same guidance in task-specific slices:

- `project-orientation`
- `backup-workflow-backend`
- `ops-and-agents`

See [`ROADMAP.md`](ROADMAP.md) for planned work and known gaps (CI, e2e tests,
multi-user support, auto-eject coverage, etc.).
