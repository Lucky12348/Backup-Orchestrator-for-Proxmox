# Architecture

```text
Browser
  |  https, session cookie
  v
Container "pbo" (Debian 13)
  pbo.service      one process: API (FastAPI), web pages, scheduler
  PostgreSQL       on localhost only
  |                                   |
  |  https, pinned certificate,       |  https, API token, pinned certificate
  |  one token per direction          v
  v                                 Proxmox VE API, PBS API (with PBS)
Host agent (root, port 8090)
  USB disks: detection, health, preparation, mounts, passthrough
```

| Part | Folder | Role |
| --- | --- | --- |
| API | `apps/api` | decides everything: runs, plannings, checks, notifications, settings |
| Web pages | `apps/web` | show the state and send the actions; built once, served by the API |
| Host agent | `apps/agent` | does what needs root on the Proxmox host, from a fixed list of actions |
| Install and update | `scripts/install` | the only code that runs as root in the container |

PBO uses the Proxmox API for the list of machines, the storages, the backups (`vzdump`),
the restores and the USB passthrough. The agent does only what this API does not offer.
With PBS, PBO drives PBS through its API; installations made before that still have a
second agent on the PBS VM ([PBS_API.md](PBS_API.md)).

## State

- PostgreSQL holds the disks, the machines, the runs and their journals, the plannings, the
  settings and the queue of notifications. Alembic creates and changes every table at start.
- Secrets are encrypted in the database with a key made from `AUTH_SECRET_KEY`, which is
  only in `/etc/pbo/pbo.env`.
- The browser gets the changes by a stream of events (`/api/v1/events`), and reads the
  API at intervals only while this stream is cut.

## Disks

A udev rule on the host starts a report when a USB disk is plugged in or out; a timer sends
one every 5 minutes as well. The agent reports USB and removable disks only, never those
of the system or of a storage. PBO uses a disk only after you accepted it.

## Backup Modes

An installation works in one backup mode, chosen in the setup wizard and fixed
afterwards (`BACKUP_MODE`, shown in Settings › About):

| Mode | Where the disk is | Who copies | State |
| --- | --- | --- | --- |
| `pbs` | handed to the PBS VM (USB passthrough) | PBS, onto a removable datastore | available |
| `direct` | stays on the Proxmox host | vzdump, full backups | available, see [DIRECT_MODE.md](DIRECT_MODE.md) |

`PBS_MODE` (`api` or `agent`) is something else: how PBO drives PBS inside the
`pbs` mode.

```text
routes, planning scheduler
        |
external_backups.py    common: states, journal, cancel, disk pulled out,
        |              notifications, end of the run
        |  get_engine()
        v
engines/base.py        BackupEngine: what a run needs
        |
        +-- engines/pbs.py    PbsEngine -> disk_handoff, external_backup_execution,
        |                     post_sync, repair_run, disk_eject, passthrough_watch
        +-- engines/direct.py DirectEngine -> direct_disks, direct_storage
                              direct_backup, direct_verify, direct_retention
```

The common code calls the engine in this order:

| Step | Backup | Verification | Repair |
| --- | --- | --- | --- |
| Before the run | `assert_idle`, `start_checks`, `plan` | same | same |
| Disk made available | `open_run`, `make_available` | same | same |
| Work | `prepare_and_copy`, `cleanup`, `refresh_contents`, `verify_copied` (if asked) | `verify_disk` | `repair` |
| End | `eject_within_run` (if asked), `end_run` | `release` or `eject_within_run`, `end_run` | same as a verification |

Between two steps the common code checks whether the run was cancelled or the
disk pulled out. A cancelled run goes to `release_cancelled`, then `end_run`.
Outside a run, the engine also answers `readiness`, `eject`, `read_contents`,
`disk_pulled`, and runs the background `watch` of the disks in use.

### Direct mode: a disk on the Proxmox host

```text
browser            makes the recovery key, shows it once
   |  POST /disks/{id}/direct/{prepare,mount,recovery-key}, /disks/{id}/eject
   v
direct_disks.py    operations followed over SSE, PBO's key (encrypted), state
   |                              |
   |  /direct-disk/*              |  Proxmox API: storage pbo-<id>
   v                              v
host agent                     direct_storage.py
direct_disk.py     refusals, content, GPT, LUKS2, ext4
   |  systemd-mount, systemctl stop
   v
PID 1              mounts /mnt/pbo/<id> in the namespace of the host
```

The agent holds every guard about the disk; the app holds the keys, the storage
and what the user sees. The agent never mounts by itself: its service has a
private mount namespace that Proxmox does not see. Before any write, the app
stores the UUIDs the disk is going to have and its key, so an interrupted
preparation can always go on. Details: [DIRECT_MODE.md](DIRECT_MODE.md).

## Restores

`restore_plan.py` examines, without writing anything: the same check serves the window, the
start, and the last look before the request to Proxmox. `guest_restores.py` then does the
work for both modes, and after a failure says what is left. Where the backup comes from is
the only difference: `direct_restore.py` or `pbs_restore.py`. See [RESTORE.md](RESTORE.md).

## Updates

PBO runs without root and cannot update itself. It creates an empty file; a systemd unit
sees it and starts the same `update` command as by hand, which chooses the version itself
([SECURITY.md](SECURITY.md)). The agent updates itself from PBO, never from another place.
