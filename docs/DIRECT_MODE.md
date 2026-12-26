# Direct mode (without PBS)

In the `direct` mode, the USB disk stays on the Proxmox host. PBO prepares it,
encrypts it, mounts it and ejects it there; no PBS server is involved.

It is one of the two ways to use PBO, chosen in the setup wizard. The disk is
managed; backups, started by hand or by a planning, are verified and old ones are
removed; whole machines are restored from PBO. How to choose:
[INSTALLATION.md](INSTALLATION.md#with-or-without-pbs). Everything else in the
documentation describes the `pbs` mode, unless it says otherwise.

## Choosing it

In the wizard, right after the account: **Without PBS**. The PBS step then disappears,
and the other steps no longer speak of PBS. Settings › About shows the mode.

- The choice can be changed until the wizard is finished, as long as no disk was
  prepared. Then it is final: `POST /api/v1/setup/mode` answers 409 (`mode_final`,
  `mode_disk_prepared`), and `BACKUP_MODE` cannot be written by any other way.
- It takes effect at once. PBO stops watching the disks for the former mode, waits for
  the end of the check in progress, then starts the watch of the new one: the two never
  run together, and PBO does not restart.
- An existing installation keeps its mode, `pbs` or `direct`, whatever is in
  `/etc/pbo/pbo.env`.
- `PBO_BACKUP_MODE=direct` preselects the choice
  ([unattended installation](INSTALLATION.md#option-b--any-debian-13-lxc)).

The last step of the wizard checks what this mode needs, tools of the host included:
`cryptsetup`, `sfdisk`, `wipefs`, `mkfs.ext4`, `systemd-mount`, and those of the
verification.

## Life of a disk

| State shown | Meaning |
| --- | --- |
| To prepare | Plugged in, not prepared yet |
| Ready | Prepared, not mounted |
| Locked | Prepared and encrypted, not open |
| Mounted | Open and mounted, its Proxmox storage is enabled |
| Ejected | Unmounted, locked and asleep: it can be unplugged |

PBO mounts a disk at the end of its preparation, then only when you ask
(**Mount**) or start a backup: not when it is plugged back in, nor after a restart of the host.

### Preparing

**Disks › Prepare the disk**. PBO shows what is on the disk, offers encryption
(on by default), shows the recovery key once, then follows each step live:

1. the old signatures are erased;
2. a GPT table and one partition, named `pbo-<id>`;
3. LUKS2 with two keys (if encrypted), then ext4;
4. mount on `/mnt/pbo/<id>`, checked from the host;
5. the Proxmox storage.

`<id>` comes from the serial number. The disk is found by serial number and its
identity (serial, device number, size, USB port) is read again right before every
write; `/dev/sdX` alone is never trusted. Once prepared, the disk is recognised by
the UUID of its partition. An interrupted preparation (disk pulled out, agent or
host restarted) goes on from the last finished step: by itself when PBO can,
otherwise with **Resume the preparation**. When the recovery key may have been lost
on the way, PBO asks you to make a new one.

### What is always refused

No confirmation lifts these:

- a disk that is not on USB, is write-protected or is too small;
- a disk of the system, or a boot partition kept by `proxmox-boot-tool`;
- a disk that is mounted, on the host or inside a service or a container, or
  declared in `/etc/fstab` or a `.mount` unit (by UUID, label, partition UUID or
  label, or any `/dev/...` path);
- a member of LVM, ZFS, RAID, bcache, Ceph or DRBD; swap;
- a disk used by another volume or open in a program;
- a disk passed to a VM or a container, by device, USB port, USB id or resource
  mapping. When `/etc/pve` cannot be read, the disk is refused too;
- a missing or ambiguous serial number, or several disks with the same one.

A disk **with data** is refused by default. PBO lists what it found (filesystems,
sizes, "former PBS datastore"…) and erases only once the name of the disk has been
typed. The confirmation holds for exactly that content: if it changes in between,
PBO asks again.

### Mounting

`pbo-agent.service` runs with `PrivateTmp=yes`, so it has its own mount
namespace: a disk mounted by the agent itself would be invisible to Proxmox. The
agent asks PID 1 instead (`systemd-mount`, a transient `mnt-pbo-<id>.mount` unit)
and reads the result in the namespace of the host (`/proc/1/mountinfo`). The
isolation of the service is unchanged.

Options: `nodev,nosuid,noexec`. The mount point is empty and immutable
(`chattr +i`) while nothing is mounted, so nothing can be written there by
mistake.

If `/mnt` is a filesystem of its own, systemd mounts the disk only once `/mnt` is
mounted. A healthy `/mnt` works. If it cannot be mounted, the disk is not either:
PBO names the unit that failed, and "Technical detail" holds what systemd says
about it. Repair that unit on the host, then click **Mount** again.

### Ejecting

The Proxmox storage is disabled, the last data is written, the disk is unmounted,
locked and put to sleep. If a program uses the disk, nothing is unmounted and PBO
says which one. A disk that is present is **never** unmounted by force.

### Pulled out without ejecting

The agent detaches the dead mount (`umount --lazy`, only once the device is gone)
and closes the orphan LUKS volume; PBO disables the storage and sends the "removed
without eject" notification. The disk can be plugged back in: ext4 is checked
before it is mounted, and PBO offers to verify the disk (see "Verification").

## Proxmox storage

One storage per disk, `pbo-<id>`:

```text
dir: pbo-<id>
        path /mnt/pbo/<id>
        content backup
        nodes <this node>
        is_mountpoint yes
        create-base-path 0
        create-subdirs 0
```

`is_mountpoint` takes the storage offline when nothing is mounted there, and the
two `create-*` options stop Proxmox from creating the folder: a backup can never
land on the system disk. The storage is also disabled whenever PBO has not mounted
the disk. The options are the same in the PVE 8 and PVE 9 sources
(`pve-storage`, branches `stable-8` and `master`).

PBO only changes a storage it created (recorded id, same type, same path).
Another storage with the same name is reported as a conflict and left alone.

## Backups

**Back up** (disk card, disk sheet, dashboard) copies the machines to the disk
with `vzdump`, Proxmox's own tool. The files can be read by any Proxmox VE, with
or without PBO.

Machines copied: the same selection as in the `pbs` mode, every VM and container
that is not ignored, or the ones chosen in a planning. Only the machines of the
node the disk is plugged into can be copied. The list is read again in Proxmox at
the start of each run: new machines are taken, deleted ones are not. When that read
fails, the journal says so and the last known list is used. A machine deleted
between the start of the run and its turn is skipped with a warning.

### Steps

1. **Mount.** A disk that is locked or not mounted is unlocked and mounted by the
   run. An ejected disk is refused until it is plugged in again or reactivated.
2. **Copy.** One `POST /nodes/<node>/vzdump` per machine, one after the other.
   Before each one, PBO asks the agent and Proxmox again: right volume, mounted,
   storage active, enough room.
3. **Contents.** The list of backups on the disk is read again.
4. **Verification**, when asked: each new copy is read back from the disk.
5. **Retention.** Old backups of the machines just copied are deleted.
6. **Eject**, when asked, inside the same run.

When some machines fail, the run still does the steps left, for the machines that
succeeded, then ends as a partial failure ("4 of 6 machines copied"). The eject
also happens then, and the notification says so. There is no eject after a
cancel, nor while a copy may still be running.

| Parameter | Value | Why |
| --- | --- | --- |
| `storage` | `pbo-<id>` | the disk |
| `mode` | `snapshot` | the machine keeps running |
| `compress` | `zstd` | |
| `prune-backups` | `keep-all=1` | without it, Proxmox applies the retention of the storage or of `/etc/vzdump.conf` and may delete older backups |
| `notification-mode`, `mailnotification` | `legacy-sendmail`, `failure` | no Proxmox message for each machine, see below |

`tmpdir`, `dumpdir`, `script` and `job-id` are never sent: they are for root.

**Proxmox messages.** The value that turns them off (`notification-mode=none`)
only exists on PVE 9. The pair above is silent on PVE 8.1 and later, with one
exception: if `/etc/vzdump.conf` holds a `mailto`, Proxmox sends a mail when the
copy of a machine fails. Before PVE 8.1 these parameters do not exist: PBO leaves
them out and Proxmox follows its own settings.

### Room on the disk

The dialog shows the estimate and the free space. A machine already copied counts
for the size of its last copy, on this disk or another one. A machine never copied
counts for the size given to its disks, which is a maximum.

- The last copies alone do not fit: the backup is refused.
- Only the maximum does not fit: a warning, the backup can start.
- Before each machine, the size of its last copy plus 1 GiB must be free,
  otherwise the run stops there.
- The disk fills up during a copy: the run stops, the unfinished file is removed
  and the earlier backups are intact.

**PBO never deletes a backup to make room.** The retention only runs after a
successful copy, so the disk needs room for one more backup of each machine than
it keeps. If a backup does not fit: delete old ones yourself, on the storage
`pbo-<id>` in Proxmox, keep fewer versions, or use a bigger disk.

### What Proxmox does not save

PBO reads the configuration of each machine and lists what is left out, before the
start and in the summary of the run. It is a warning, not an error.

- Containers: the mount points without the "Backup" option, the folders of the
  host shared with the container (bind mounts) and the devices.
- VMs: the disks with `backup=0`.

### Progress

- VM: percentage and speed, from the log of `vzdump`.
- Container: `vzdump` gives no percentage. PBO shows the data written and the time
  spent. The data written is the growth of the used space of the disk.
- Another Proxmox backup is running: `vzdump` waits for it (3 hours by default),
  and the journal says so.

### When something goes wrong

| Event | What PBO does |
| --- | --- |
| A machine fails | The next ones are copied. The run ends as a partial failure, with each machine and its reason |
| Cancel | Stops the Proxmox task, waits for its real end, removes the unfinished file. The disk stays mounted |
| Disk pulled out | Stops the task at once (a VM can be slowed down while `vzdump` waits), detaches the dead mount, notifies |
| PBO restarts | The task goes on in Proxmox. PBO finds it again by its UPID, follows it and copies the machines left. A copy is never started twice |
| Agent or Proxmox services restart | The run waits (5 and 10 minutes) and goes on. The agent is never updated during a run |
| Host restarts | The copy in progress is lost, the run fails. Mount the disk again |

A disk cannot be ejected while a `vzdump` writes on it, even one started outside
PBO.

**Machine still locked.** Proxmox unlocks a machine at the end of its backup. If
it could not, PBO shows the command and never runs it. Make sure no backup of this
machine is running, then, on the host:

```bash
qm unlock <vmid>     # VM
pct unlock <vmid>    # container
```

### Unfinished files

A copy counts only once its task ended well and its file is there, not empty.
Otherwise the agent removes what this task left: `.vma.dat`, `.tar.dat` or the
`.tmp` folder.

The agent refuses everything else. It takes a plain file name, which must match
the machine and the time of the task, only in the `dump` folder of the volume PBO
prepared, and only once the task is over. Links, finished backups and files that
are still open are refused. If the disk was pulled out, the removal happens at the
next mount of the same volume.

The `.log` file of a cancelled copy is removed the same way, by its exact name. The
one of a failed copy says why it failed: it stays until the next successful
backup of that machine.

### Contents

The list comes from Proxmox (`GET /nodes/<node>/storage/pbo-<id>/content`) after
each mount and each backup, and can still be read once the disk is unplugged. It
feeds the coverage of the dashboard and the Resources page. A `vzdump` file added
by hand is listed too, marked as not created by PBO.

## Verification

With "Verify the copy" ticked, the host agent reads each new file back from the
disk, once. In that single reading it computes the SHA-256 and tests the archive:

- `zstd` decompresses everything (it checks its own checksum);
- a VM goes through `vma verify -`, which reads its standard input and writes
  nothing on the host;
- a container goes through a full read by `tar`.

The data is written to the disk first, then dropped from the memory cache for that
file only (`posix_fadvise`): what is read really comes from the disk. The reading
has a low priority, one at a time.

**What it proves.** The first reading proves that the archive is complete and
readable. The next ones compare it with the checksum of the first one: they also
prove that it has not changed since. Neither proves that the machine starts: only
a restore does.

| Result | Meaning |
| --- | --- |
| Verified | complete, readable, and unchanged if it had a checksum |
| Damaged | the archive is wrong, or is no longer the one that was copied |
| Read error | the disk does not give the data back: the disk itself may be failing |
| Not verified | nothing is known: reading interrupted, file changed meanwhile, tool missing. **Never** counted as damaged |

**Verify the disk** (disk sheet, menu of the disk) reads every backup PBO made on
it, those older than this feature included: a backup without a checksum is tested,
then gets one. It can take hours and can be cancelled. PBO offers it after a
removal without eject.

**A damaged backup** is shown on the disk, in Resources and in a notification. It
does not count as a backup, and PBO never deletes it by itself. "Back up again"
copies that machine alone, "Delete" removes the damaged file after a confirmation.
There is no "Repair": no second copy exists to repair from.

If `vma` (package `pve-qemu-kvm`, part of Proxmox VE) or `zstd` is missing, the
result is "not verified" and the journal gives the command to run.

### Checking without PBO

Next to each verified backup, `<backup>.sha256` holds the checksum, the date and
the result; no machine name (only the number, in the file name), no secret. On any
Linux, with the disk mounted:

```bash
cd /mnt/pbo/<id>/dump
sha256sum -c --ignore-missing *.sha256
```

Each good file answers `OK`. Proxmox does not know these files; PBO removes one
together with its backup.

## Retention

After a successful copy, PBO applies the setting of the disk (last, weekly,
monthly versions) with the algorithm of Proxmox, in the time zone of the host.
Before a change is saved, the disk sheet says how many backups would leave.

A backup is deleted only if **all** of this is true, checked again just before:

- PBO made it, on this volume, and the file is still the same;
- it is not protected in Proxmox, nor damaged;
- the same machine was copied by **this** run, and that copy was found good if the
  verification was asked;
- that newer copy is really on the disk.

So a machine that failed, was skipped or was deleted in Proxmox never loses its
backups. Files added by hand are neither counted nor deleted.

Each file is deleted on its own, through the Proxmox API, and PBO waits for the end
of the task. `prunebackups` is never used: it would also count and delete what you
added by hand. The journal says what is kept and why. A problem here is a
warning: the backup remains a success.

## Restore

Step by step, for the operator, and without PBO: [RESTORE.md](RESTORE.md). Here: what
is checked, and what Proxmox really does.

A restore is a run like a backup: history, live progress, journal, notifications,
cancellation. One operation at a time: a planning that comes due waits, and neither
the retention nor "Delete" can remove a backup being restored. The disk is unlocked
and mounted by the run, and stays mounted unless "Eject the disk at the end" is
ticked.

### Calls

| | VM | Container |
| --- | --- | --- |
| Request (token of PBO) | `POST /nodes/{node}/qemu`, `archive` | `POST /nodes/{node}/lxc`, `ostemplate`, `restore=1` |
| Task | `qmrestore` | `vzrestore` |

- `unique=1` (new MAC addresses) when the original still exists. `start` is never sent.
- `force=1` is sent **only** to replace a machine. No other way exists: without it,
  Proxmox refuses a number in use (`check_vmid_unused`, `create_vm` of
  `PVE/API2/Qemu.pm` and `PVE/API2/LXC.pm`). Deleting the machine first would be
  worse: it would be gone before the archive is even opened.
- No root command of the agent is used.

### What Proxmox destroys when it replaces a machine

Read in qemu-server 9.2.26 and 8.4.10, pve-container 6.1.30 and 5.3.6:

- **VM**, `$restore_cleanup_oldconf`, called by `restore_vma_archive`
  (`PVE/QemuServer.pm`): once the header of the archive is read, each current disk
  whose slot (`scsi0`...) is also in the backup is destroyed, **before** the new one
  is allocated. The other disks stay, as `unusedN`. A failure after this point leaves
  a machine without its disks.
- **Container**, `create_vm` (`PVE/API2/LXC.pm`), then `destroy_lxc_container`
  (`PVE/LXC.pm`): the new volumes are made first, so the storage must hold the old and
  the new ones together. Then **every** volume the container owns is destroyed,
  those with `backup=0` and the unused ones included. Bind mounts and device mounts
  are dropped from the configuration. The archive is extracted afterwards: a failure
  then leaves nothing.

This is why PBO refuses, with no way to force it, as soon as one volume of the machine
is not in the backup.

### Replacing: all the conditions

Checked by the API, again before the backup is read back, and once more just before
the request to Proxmox:

- same type, same number, on this node, and a backup made by PBO;
- stopped, not locked, not protected, not a template, not managed by HA;
- its snapshots, which are lost, were shown and accepted one by one by name; the
  volumes named in the snapshots count too;
- its exact name was typed;
- no volume is missing from the backup: `backup=0`, bind mounts, device mounts,
  unused volumes, volumes added since. A volume with another name than in the backup
  is only recognised if PBO itself restored it;
- enough room for the full size of the disks;
- the backup was read back **by this run**: checksum, or full test the first time.

### Interruptions

- The request is written in the database before it is sent, and the identifier of the
  task right after. PBO restarted: the same task is followed, never a second one.
- Before the request, PBO notes what exists under the target number. After a
  cancellation, a failure or a disk pulled out, it looks at what is left, and removes
  it if it is certain that this restore made it (next section).
- A replaced machine whose old disks were already destroyed is reported as **no longer
  usable**, with "Restore again from this backup".

### What a failed restore to a new number leaves

It depends on the version of Proxmox:

| | What `create_vm` does when the task fails or is stopped |
| --- | --- |
| VM, qemu-server 8.4.10 and 9.x up to 9.2.15 (`PVE/API2/Qemu.pm`) | Only removes the `create` lock. The configuration stays, empty or with `memory: 128` alone (`restore_vma_archive`, `PVE/QemuServer.pm`), sometimes with volumes next to it |
| VM, qemu-server 9.2.16 and later | Removes the volumes and the configuration. If a volume cannot be removed, the configuration stays with its `create` lock |
| Container, pve-container 5.3.6 and 6.1 (`PVE/API2/LXC.pm`) | Removes the volumes, then the configuration. Since about 6.1.24, it stays locked if a volume is left |
| Task killed before it could tidy up | The `create` lock stays |

PBO then removes the leftovers with its token, when **all** of this is true, read again
at that moment:

- the task is over and did not succeed;
- the number was free before the request, and no other task made a machine with it since;
- the machine is stopped and has no snapshot;
- its configuration is exactly what Proxmox reserves a number with: nothing, or
  `memory: 128`.

It removes the volumes that appeared since the request, one by one, by their exact
name, then the empty configuration. A volume still busy is tried again every 30
seconds for one hour, also after a restart of PBO.

- A `create` lock is never lifted by PBO, and Proxmox refuses it to a token
  (`skiplock` is for root): the run shows the commands.
- Anything else stays untouched, and the run says that PBO is not sure.
- `--destroy-unreferenced-disks` is neither used nor shown: it looks for the disks of
  this number on **every** storage, and would also delete an older one that has nothing
  to do with the restore. The commands name each volume (`pvesm free <volume>`).

If the task had just succeeded when the operator cancelled, the finished machine is
removed under the same proof that this task made it.

### What Proxmox does not put back

- Volumes with `backup=0`: a VM comes back without them, a container gets them back
  **empty**.
- Bind mounts, devices, and `lxc.*` settings of a container: only root may set them.
- A VM with USB or PCI devices of the host is refused: Proxmox only lets root restore
  it. PBO shows the command.

## Plannings

Same screens and same rules as in the `pbs` mode: expected disk, window, rotation,
confirmation, skipped date, start now, chosen machines. At the planned time the run
unlocks and mounts the disk itself. A disk plugged in later, inside the window,
starts it then. A disk ejected but still plugged in is waited for: reactivate it,
or unplug it and plug it back in.

- One backup at a time: a second planning, or a `vzdump` started by Proxmox on the
  same disk, makes the run wait. If the window ends first, the date is "missed".
- PBO restarted before, during or after the planned time: nothing is started twice.
- Plannings made before this version start at their next date. No past date is
  caught up.

## Encryption keys

Each encrypted disk has two keys:

| Key | Made by | Kept by |
| --- | --- | --- |
| PBO's key (256 bits) | PBO | PBO, encrypted in its database with `AUTH_SECRET_KEY` |
| Recovery key (200 bits) | your browser | **you only**: shown once, never stored |

- Keys reach `cryptsetup` through its standard input only. They are never in an
  argument, a log, an error, the history or an API answer.
- **Replace the recovery key** (menu of the disk, while it is plugged in) makes a
  new one; the former one stops working once the new one is known to open the disk.
- If PBO is lost (database or `AUTH_SECRET_KEY`), the recovery key is the only way
  in. If both are lost, so is the content of the disk.

### Opening a disk without PBO

On any Linux with `cryptsetup`, as root:

```bash
# 1. The partition whose PARTLABEL starts with "pbo-"
lsblk -o NAME,SIZE,SERIAL,PARTLABEL,FSTYPE

# 2. Unlock it: type the recovery key, in capitals, with its dashes
cryptsetup open /dev/sdX1 pbo-recovery

# 3. Mount it read-only
mkdir -p /mnt/recovery
mount -o ro /dev/mapper/pbo-recovery /mnt/recovery

# 4. When you are done
umount /mnt/recovery
cryptsetup close pbo-recovery
```

A disk prepared without encryption is a plain ext4 partition: skip step 2 and
mount `/dev/sdX1`.

## Checking on a real host

On a test machine, [the end-to-end bench](E2E.md) plays these checks and more. By
hand:

With the disk in the state "Mounted", in a root shell of the **Proxmox host**
(not the container):

```bash
grep /mnt/pbo /proc/1/mountinfo      # what the host sees: one line per disk
findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS /mnt/pbo/<id>
systemctl status mnt-pbo-<id>.mount  # mounted by systemd, not by the agent
pvesm status --storage pbo-<id>      # active, with the size of the disk
```

After an eject:

```bash
grep /mnt/pbo /proc/1/mountinfo      # nothing
ls -A /mnt/pbo/<id>                  # empty
touch /mnt/pbo/<id>/x                # refused: Operation not permitted
ls /dev/mapper/ | grep pbo-          # nothing
pvesm status --storage pbo-<id>      # disabled
```

After a backup, with the disk mounted:

```bash
pvesm list pbo-<id>                  # one line per backup
ls -la /mnt/pbo/<id>/dump            # no .dat file, no .tmp folder
zstd -t /mnt/pbo/<id>/dump/<file>    # the file can be read to its end
zstd -dc /mnt/pbo/<id>/dump/<file>.vma.zst | vma verify -   # VM: what PBO runs
qm config <vmid> | grep lock         # nothing (pct config for a container)
```

The best proof that a backup works is a restore to a **new** number, from PBO, then a
start with its network card disconnected.

## What does not work yet

- Restoring single files, or one disk of a machine.
- Restoring to another node of the cluster than the one of PBO.
- Backing up the machines of another node: the disk is only seen by the node it is
  plugged into.
- Copying only what changed: `vzdump` always writes complete backups.
- Changing the mode of an installation in use, or reading in one mode a disk prepared
  in the other.
- One host agent serves one PBO: pairing it with a second one takes it away from the
  first.

## Tests

- `apps/agent/tests/test_direct_disk.py`: every refusal and every resume, with
  simulated commands.
- `apps/agent/tests/test_direct_disk_root.py`: the real commands on a loop device
  with GPT, LUKS2 and ext4. It needs root and systemd as PID 1, and is skipped
  otherwise; CI runs it (job "direct disk"). It holds the proof of the mount: the
  code runs in a service with `PrivateTmp=yes`, where a plain `mount` is not seen
  by the host and the mount made by PBO is.
- `apps/agent/tests/test_dump_files.py`: the removal of unfinished files, with
  forged names, links and finished backups. The root job above also runs it on the
  real encrypted volume.
- `apps/api/tests/test_direct_backup.py`: backups from start to end, with Proxmox
  and the agent simulated at the network level (`vzdump_fake.py`).
- `apps/agent/tests/test_verify_dump.py`: truncated file, one byte changed, read
  error, file replaced while it is read, program killed. The root job reads real
  archives back from the encrypted volume. **`vma` cannot be installed on the CI
  runner** (it needs the Proxmox repository): there, `vma_standin.py` replaces it and
  checks the same header and block rules. On a machine that has `vma`, the
  tests use the real one.
- `apps/api/tests/test_direct_verify_retention.py`: verification, damaged backups,
  every condition of the retention, and random histories after which each machine
  still has a good backup. `fixtures/pve_prune.json` holds the answers of the
  original Perl code of Proxmox to 74 series.
- `apps/api/tests/test_direct_planning.py`: plannings, restarts, waits.
- `apps/api/tests/test_direct_restore.py`: every refusal, the restarts, what is left
  after a failure. `restore_fake.py` does what the sources of Proxmox say, step by
  step; a real Proxmox only runs in the [bench](E2E.md).
- `apps/api/tests/test_direct_mode.py`: the mode, the keys, the storage, the
  watch, and a search for the keys in every output.
- `apps/web/tests/phase83.test.ts`, `phase84.test.ts`, `phase841.test.ts`, `phase85.test.ts`, `phase851.test.ts`: the pages, the texts, the run
  window.
