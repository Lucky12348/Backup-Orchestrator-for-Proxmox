# Direct mode (without PBS)

In the `direct` mode, the USB disk stays on the Proxmox host. PBO prepares it,
encrypts it, mounts it and ejects it there; no PBS server is involved.

**State: experimental.** The disk is fully managed, but backups (Phase 8.4) and
restores (Phase 8.5) do not exist yet. The choice between the two modes comes to
the first-run wizard in Phase 8.6. Everything else in the documentation describes
the `pbs` mode, unless it says otherwise.

## Turning it on (tests only)

The mode is decided once, before the wizard is finished. On a **new** container,
right after the installation:

```bash
echo 'PBO_EXPERIMENTAL_DIRECT=1' >> /etc/pbo/pbo.env
systemctl restart pbo
```

Then open PBO and go through the wizard: the PBS step is not there, and no text
of the other steps is about PBS. Settings ›
About shows the mode.

- As soon as `direct` is stored it stays, even without the variable. To go back
  to `pbs`, install a new container.
- An installation already in use stays in `pbs`, even with the variable.
- `BACKUP_MODE` cannot be changed from the interface nor the API.

## Life of a disk

| State shown | Meaning |
| --- | --- |
| To prepare | Plugged in, not prepared yet |
| Ready | Prepared, not mounted |
| Locked | Prepared and encrypted, not open |
| Mounted | Open and mounted, its Proxmox storage is enabled |
| Ejected | Unmounted, locked and asleep: it can be unplugged |

PBO mounts a disk at the end of its preparation, then only when you ask
(**Mount**): not when it is plugged back in, nor after a restart of the host.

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
before it is mounted.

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

## What does not work yet

- A backup answers "not available yet" and no run is created.
- A planning can be created. When it is due it is closed as cancelled, with no
  failure and no "missed rotation" notification.
- Contents, retention and verification of a disk are hidden: they come with the
  backups.

## Tests

- `apps/agent/tests/test_direct_disk.py`: every refusal and every resume, with
  simulated commands.
- `apps/agent/tests/test_direct_disk_root.py`: the real commands on a loop device
  with GPT, LUKS2 and ext4. It needs root and systemd as PID 1, and is skipped
  otherwise; CI runs it (job "direct disk"). It holds the proof of the mount: the
  code runs in a service with `PrivateTmp=yes`, where a plain `mount` is not seen
  by the host and the mount made by PBO is.
- `apps/api/tests/test_direct_mode.py`: the mode, the keys, the storage, the
  watch, and a search for the keys in every output.
- `apps/web/tests/phase83.test.ts`: the pages.
