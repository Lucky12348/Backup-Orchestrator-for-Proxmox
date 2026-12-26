# API permissions (Proxmox VE and PBS)

The setup wizard creates one dedicated identity on each side, with the
smallest set of privileges the current code needs. Nothing runs with
`root@pam` tokens.

| Side | User | Token | Created by |
|---|---|---|---|
| Proxmox VE | `pbo@pve` (PVE realm, no password) | `pbo@pve!pbo` (privilege separation on) | the host agent: `POST /pve/provision-access` (`apps/agent/src/agent/pve_access.py`) |
| PBS | `pbo@pbs` (PBS realm, no password) | `pbo@pbs!pbo` | the app, with a PBS ticket from the root@pam password typed once (`apps/api/app/services/pbs_provisioning.py`) |

Both runs are idempotent: the user and role are updated, and the token is
**deleted then re-created** (neither PVE nor PBS ever returns an existing
token secret). The new secret is stored encrypted in the app database and is
never logged.

## What each mode uses

The role `PBO` holds the same nine privileges in both modes: each mode uses all of
them, not always for the same reason. So the choice of the mode, and a change of mind
in the wizard, never touch the role nor the token.

| Privilege | Without PBS | With PBS |
|---|---|---|
| `Sys.Audit` | status, Proxmox jobs, tasks of the other users, time zone of the host | status, Proxmox jobs |
| `Sys.Modify` | create and change the Proxmox jobs; restore a privileged container | the same, and the list of the USB devices before the disk is passed to the PBS VM |
| `VM.Audit` | list the machines, read their configuration | the same |
| `Datastore.Allocate` | the storage of each USB disk (create, enable, disable), its list of backups; Proxmox jobs; remove what a failed restore left | Proxmox jobs; read a backup before a restore; remove what a failed restore left |
| `VM.Backup` | every backup (`vzdump`), "Run now" on a Proxmox job | "Run now" on a Proxmox job |
| `Datastore.AllocateSpace` | write the backups on the disk, delete the old ones; room of a restore | "Run now"; room of a restore |
| `VM.Allocate` | restore a machine | the same |
| `VM.Config.Disk` | restore a container with several storages or folders of the host | the same |
| `SDN.Use` | restore a machine with a network card | the same |

On PBS: **nothing** without PBS; the three ACLs [below](#pbs--built-in-roles-pbs-has-no-custom-roles)
with PBS.

The last step of the wizard reads the effective rights of both tokens. It names each
missing privilege, with the command that adds it.

## Proxmox VE — custom role `PBO`, ACL `/` (user and token, propagate)

Privileges were derived from every `ProxmoxClient` call
(`apps/api/app/services/proxmox_client.py`) and the setup probe, and checked
against the PVE source (`PVE/API2/Backup.pm`, `PVE/API2/Hardware/USB.pm`,
`PVE/API2/Cluster.pm`).

| Privilege | Needed by (API call → app feature) | Check in PVE |
|---|---|---|
| `Sys.Audit` | `GET /cluster/status` (Integrations › Proxmox status); `GET /cluster/backup`, `GET /cluster/backup/{id}` (backup jobs list, planning coverage) | `perm / Sys.Audit` |
| `Sys.Modify` | `GET /nodes/{node}/hardware/usb` (find the USB disk before passthrough, `disk_handoff.py`); `POST /cluster/backup`, `PUT/DELETE /cluster/backup/{id}` (create / edit / delete vzdump jobs from the UI) | `perm / Sys.Modify` |
| `VM.Audit` | `GET /nodes/{node}/qemu`, `GET /nodes/{node}/lxc` (inventory sync; PVE only lists guests with `VM.Audit`), `GET /nodes/{node}/qemu/{vmid}/config`; direct mode: `GET /nodes/{node}/lxc/{vmid}/config` (what Proxmox leaves out of a backup, lock left behind) | `perm /vms/{vmid} VM.Audit` |
| `Datastore.Allocate` | vzdump jobs: PVE checks it on `/storage/<job storage>` when a job is created or its storage changed. Direct mode (docs/DIRECT_MODE.md): `GET /storage` (find the storage of a disk), `POST /storage` (create it), `PUT /storage/{id}` (enable, disable); only storages PBO created, `services/direct_storage.py`. Direct mode backups: PVE asks for it on the storage as soon as a vzdump carries `prune-backups` (PBO sends `keep-all=1`, so that nothing is deleted); list of the backups of the storage. Restores, both modes: read the backup on its storage, and `DELETE /nodes/{node}/storage/{storage}/content/{volid}` for one volume left by a failed restore to a new number (`services/guest_restores.py`) | `PVE/Storage.pm: check_volume_access`; `PVE/API2/Storage/Content.pm: delete`; `Backup.pm: assert_param_permission_create/update`; `Storage/Config.pm: perm /storage Datastore.Allocate` |
| `VM.Backup` | `POST /nodes/{node}/vzdump` with a job's parameters: "Run now" on a Proxmox backup job (`services/pve_job_runs.py`, same call as PVE's own "Run now" button); followed with `GET /nodes/{node}/tasks/{upid}/status` (the token reads its own tasks). Direct mode: the same call, once per machine, on the storage of the disk (`services/direct_backup.py`); its task is stopped with `DELETE /nodes/{node}/tasks/{upid}` (the token stops its own tasks); with `Datastore.AllocateSpace`, `DELETE /nodes/{node}/storage/{storage}/content/{volid}` deletes one old or damaged backup PBO made (`services/direct_retention.py`) | `perm /vms/{vmid} VM.Backup` (checked per guest) |
| `Datastore.AllocateSpace` | the same vzdump writes its archive to the job's storage, or to the disk in direct mode, where it also allows deleting a backup (row above) | `perm /storage/<job storage> Datastore.AllocateSpace` |
| `VM.Allocate` | Restore, both modes (`services/guest_restores.py`): `POST /nodes/{node}/qemu` (`archive`) and `POST /nodes/{node}/lxc` (`ostemplate`, `restore=1`), to a free number or over an existing machine; `DELETE /nodes/{node}/{qemu\|lxc}/{vmid}`, only for what this restore has just made: the empty configuration left by a failure, or the finished machine when the operator cancels at the very end | `PVE/API2/Qemu.pm` and `PVE/API2/LXC.pm`, `create_vm`: `VM.Allocate` on `/vms/{vmid}`; `destroy_vm`: the same |
| `VM.Config.Disk` | Restore of a container with folders or devices of the host, or whose volumes were on several storages: PBO then has to name each volume (`rootfs`, `mpN`) in the request | `PVE/API2/LXC.pm`, `create_vm` → `PVE/LXC.pm`, `check_ct_modify_config_perm` |
| `SDN.Use` | Restore of any machine with a network card: Proxmox checks the right to use its bridge | `/sdn/zones/localnetwork/{bridge}`: `PVE/QemuServer.pm`, `check_restore_permissions` → `check_bridge_access`; `PVE/LXC.pm`, `check_bridge_access` |

The last three are for the restores (Phase 8.5; Phase 8.5.1 in PBS mode), and used by
nothing else. The room on the target storage needs `Datastore.AllocateSpace`, and a
**privileged** container `Sys.Modify`: both are already there. PBO asks Proxmox for
the effective rights of its token (`GET /access/permissions?path=…`) before a
restore starts, and shows the command below if one is missing.

The backups and the retention of the direct mode need no privilege of their own
(Phases 8.4 and 8.4.1): the tasks of other users, read to know whether a backup is
writing on the disk, and the time zone of the host (`GET /nodes/{node}/time`, for
the weeks and months of the retention) need `Sys.Audit`. It uses none of the PBS access below.

**Existing installs** (before Phase 8.5; in PBS mode, before Phase 8.5.1), on the Proxmox host. The token stays the
same:

```bash
pveum role modify PBO --privs "Sys.Audit,Sys.Modify,VM.Audit,Datastore.Allocate,VM.Backup,Datastore.AllocateSpace,VM.Allocate,VM.Config.Disk,SDN.Use"
```

A token provisioned before Phase 5h.1 also lacks `VM.Backup` and `Datastore.AllocateSpace`: "Run now" answers
`pve_permission_missing`, and a backup in direct mode fails for each machine, with the same command
(or Integrations › Proxmox › Reconfigure, which re-creates the token).

Not granted, on purpose:

- `VM.Config.HWType` and the other `VM.Config.*` (except `VM.Config.Disk` above): the USB passthrough (`qm set -usbN`) is
  done by the **host agent** as root (raw `host=` USB passthrough is
  restricted to `root@pam` by PVE anyway).
- `VM.GuestAgent.Audit` (PVE 9) / `VM.Monitor` (PVE 8): the PBS VM address
  shown by the wizard is read by the host agent (`qm guest cmd <vmid>
  network-get-interfaces`, root, local), not through the API token.
- `VM.PowerMgmt`: PBO never starts nor stops a machine.
- `Mapping.Use`: a VM that uses devices of the host is refused, with the command to
  restore it as root.
- The vzdump parameters `tmpdir`, `dumpdir`, `script` and `job-id`, reserved to
  root: PBO never sends them.

`GET /version` and `GET /nodes` need no privilege.

## PBS — built-in roles (PBS has no custom roles)

ACLs are set for the user **and** the token: a PBS token gets the
intersection of its own ACLs and its user's. Privileges per endpoint are
listed in [PBS_API.md](PBS_API.md#endpoints-used-checked-against-the-pbs-4x-api-schema).

| Path | Role | Privileges used | Why this role |
|---|---|---|---|
| `/system/disks` | `Admin` | `Sys.Audit` (disk list, guards), `Sys.Modify` (wipe, create removable datastore, mount / unmount) | `Admin` is the only built-in role with `Sys.Modify`; the ACL is limited to the disks subtree |
| `/system/tasks` | `Audit` | `Sys.Audit` (list and follow PBS tasks the token did not start, e.g. sync jobs) | read-only |
| `/datastore` | `Admin` | `Datastore.Allocate` (`POST /config/datastore`: re-create a deleted configuration with reuse-datastore), `Datastore.Modify` (PBO marker, mount), `Datastore.Backup` (local sync jobs), `Datastore.Read`/`Audit` (source datastore, snapshot inventory, disk contents), `Datastore.Prune`/`Modify` (retention: prune-datastore, then gc — Phase 5f), `Datastore.Verify` (verify of the copied snapshots — Phase 5f) | `Admin` is the only built-in role with `Datastore.Allocate` (`DatastoreAdmin` = Audit, Modify, Read, Verify, Backup, Prune); target datastores do not exist yet when the ACL is set, so it sits on the parent path |

### Privileges per call (PBS 4.x source, `access:` blocks + in-handler checks)

| Call (disk path) | Privileges |
|---|---|
| `GET /nodes/{node}/disks/list` | `Sys.Audit` on `/system/disks` |
| `PUT …/disks/wipedisk`, `POST …/disks/directory` (first creation, removable) | `Sys.Modify` on `/system/disks` |
| `POST /config/datastore` (re-create, `backing-device`, `reuse-datastore`) | `Datastore.Allocate` on `/datastore` **and** `Sys.Modify` on `/system/disks` |
| `PUT /config/datastore/{name}` (PBO marker) | `Datastore.Modify` |
| `POST /admin/datastore/{store}/mount` / `unmount` | `Datastore.Modify` + `Sys.Modify` on `/system/disks` |
| status, snapshots | `Datastore.Audit` |
| local sync job (`/config/sync`, `/admin/sync/{id}/run`) | `Datastore.Backup` (target), `Datastore.Read`/`Audit` (source) |
| `prune-datastore` | `Datastore.Modify` or `Datastore.Prune` |
| `gc` | `Datastore.Modify` |
| `verify` | `Datastore.Verify` |
| following tasks of other users (sync job) | `Sys.Audit` on `/system/tasks` |

The first creation goes through `disks/directory` (`Sys.Modify` only): a token
with `DatastoreAdmin` on `/datastore` could create a datastore but not
re-create a deleted configuration (403 "permission check failed", real test
5f.1). `datastore remove` deletes the ACLs of `/datastore/<name>` (unless
`--keep-job-configs`); PBO never set any — its ACL is on `/datastore` and
survives — so nothing has to be re-applied.

**Checked before every run**: `GET /access/permissions?path=…` (a token may
read its own privileges, `services/pbs_permissions.py`). A missing privilege
= no run, readiness reason `pbs_token_cannot_create_datastore` /
`pbs_token_missing_privileges` with the exact command to run on PBS; a 403
during a run is reported the same way (`pbs_permission_denied` when PBS cannot
tell which one).

**Existing installs** (provisioned with `DatastoreAdmin`), on PBS:

```bash
proxmox-backup-manager acl update /datastore Admin --auth-id pbo@pbs
proxmox-backup-manager acl update /datastore Admin --auth-id 'pbo@pbs!pbo'
```

The wizard refuses PBS older than **3.3** (no removable datastores, so no API
mode) before creating anything.

## Manual setup

The wizard's "Manual configuration (advanced)" sections print the exact
commands (`GET /api/v1/setup/manual-commands`), for example on PVE:

```bash
pveum role add PBO --privs "Sys.Audit,Sys.Modify,VM.Audit,Datastore.Allocate,VM.Backup,Datastore.AllocateSpace,VM.Allocate,VM.Config.Disk,SDN.Use"
pveum user add pbo@pve --comment "Proxmox Backup Orchestrator"
pveum user token add pbo@pve pbo --privsep 1
pveum acl modify / --users pbo@pve --roles PBO
pveum acl modify / --tokens 'pbo@pve!pbo' --roles PBO
```

and on PBS:

```bash
proxmox-backup-manager user create pbo@pbs --comment "Proxmox Backup Orchestrator"
proxmox-backup-manager user generate-token pbo@pbs pbo
proxmox-backup-manager acl update /system/disks Admin --auth-id pbo@pbs
proxmox-backup-manager acl update /system/disks Admin --auth-id 'pbo@pbs!pbo'
proxmox-backup-manager acl update /system/tasks Audit --auth-id pbo@pbs
proxmox-backup-manager acl update /system/tasks Audit --auth-id 'pbo@pbs!pbo'
proxmox-backup-manager acl update /datastore Admin --auth-id pbo@pbs
proxmox-backup-manager acl update /datastore Admin --auth-id 'pbo@pbs!pbo'
```

The PVE privilege list is defined twice (agent and API, they cannot import
each other); `test_manual_commands_match_the_agent_privileges` fails if they
diverge.

## Removing the identities

On the PVE host: `bash pbo-agent-install.sh --uninstall --purge-pve-access`
(deletes `pbo@pve!pbo`, `pbo@pve` and the `PBO` role). On PBS:
`proxmox-backup-manager user remove pbo@pbs` (its tokens and ACLs go with it).
