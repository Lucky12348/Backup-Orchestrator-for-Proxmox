---
name: backup-workflow-backend
description: Work safely on the FastAPI backend and backup orchestration flows in proxmox_backup_orchestrator. Use when changing API routes, backend services, models, schemas, planning, notifications, disk handling, USB handoff, or PBS external backup execution.
---

# Backup Workflow Backend

Read these files first:

- `apps/api/app/main.py`
- `apps/api/app/api/router.py`
- `apps/api/app/core/config.py`
- `apps/api/app/services/`
- `apps/api/app/api/routes/`

Understand the backend shape before editing:

- Routes in `apps/api/app/api/routes/` expose the HTTP surface.
- Services in `apps/api/app/services/` hold most orchestration logic.
- Models in `apps/api/app/models/` define persisted state.
- Schemas in `apps/api/app/schemas/` define request and response contracts.
- The app applies the Alembic migrations (every table, baseline `0000`), imports a legacy .env once and seeds demo data only with `DEV_SEED=true`, all from `apps/api/app/main.py`.

Follow the main execution chain for external backup work:

1. Start at `apps/api/app/api/routes/external_backups.py`, `disks.py`, or `agent.py`.
2. Trace into `apps/api/app/services/external_backup_execution.py`, `external_backups.py`, `disk_handoff.py`, `host_agent.py`, and `external_backup_agent.py`.
3. Verify which calls go to the Proxmox host agent and which go to the PBS agent.
4. Confirm the persisted side effects in the relevant models before changing behavior.

Treat these areas as sensitive:

- `external_backup*`: removable-media orchestration, progress callbacks, cleanup, run status.
- `disk_*`, `disks.py`, `disk_handoff.py`: destructive or hardware-adjacent workflows.
- `engines/`: `get_engine()` alone chooses how a run works (`pbs` | `direct`). `direct_disks.py`, `direct_storage.py`: disk kept on the Proxmox host, encryption keys (never in a log, an error or an answer); see "Direct mode" in `AGENTS.md`. `direct_backup.py`, `direct_contents.py`, `vzdump.py`: copies with vzdump, which never delete a finished backup; see "Direct mode backups". `direct_verify.py`, `direct_retention.py`: reading back, and the only code that deletes a backup; see "Direct mode: verification, retention, plannings".
- `planning*`: scheduler behavior, reminders, planning assumptions.
- `notifications*`: one Apprise engine (catalog, channels, queue, inbox); messages only from catalog terms, in the admin language (B55).
- `run_control.py` / `external_backups.py`: a cancel is honoured at safe points only (PBS waits marked cancellable, checkpoints), then the disk is released (B56).
- `proxmox_*` and `pbs_*`: external system integration and sync state.

Verify environment assumptions before changing behavior:

- Read `apps/api/app/core/config.py`.
- Cross-check `.env.example` for variable names, defaults, and deployment expectations.
- Cross-check `infra/docker/docker-compose.yml` for what is actually injected in the app VM stack.

Prefer these tests when touching backend orchestration:

- `apps/api/tests/test_external_backup_execution.py`
- `apps/api/tests/test_external_backup_conflicts_progress.py`
- `apps/api/tests/test_disk_handoff.py`
- `apps/api/tests/test_disks.py`
- `apps/api/tests/test_notifications_engine.py`, `test_notifications_b55.py` (every event in both languages, inbox)
- `apps/api/tests/test_run_cancel.py` (B56: cancel at any step, disk released)
- `apps/api/tests/test_planning_events.py`
- `apps/api/tests/test_pbs_coverage.py`

When changing API behavior:

- Update the route, service, schema, and tests together.
- Preserve auth boundaries in `apps/api/app/api/router.py`.
- Keep public callback routes and protected operator routes distinct.

When changing privileged workflows:

- Read `docs/OPERATIONS.md`, `docs/INSTALLATION.md`, and `docs/SECURITY.md` first.
- Do not weaken token checks, callback trust, or network-scope assumptions without updating the docs and deployment story.
