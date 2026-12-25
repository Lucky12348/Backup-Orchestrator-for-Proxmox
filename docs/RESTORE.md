# Restore

- **Direct mode** (no PBS): [from PBO](#direct-mode-from-pbo), or
  [without PBO](#direct-mode-without-pbo).
- **PBS mode**: restore from Proxmox, on the PBS storage. After a disaster:
  [mount the disk again](#pbs-mode-after-a-disaster).

## Direct mode, from PBO

"Restore" is on the page of the disk (each line of its contents), in the menu of a
machine in Resources, in the menu of a disk and in Ctrl+K. **Resources › Restore a
machine** also lists the machines that no longer exist in Proxmox, and the backups of
the disks that are not plugged in.

1. Choose the backup. A damaged one cannot be chosen; one that was never verified is
   read in full first, which can take a long time.
2. Choose where:
   - **A new machine** (default): the number comes from Proxmox and can be changed. If
     the original still exists, the new one gets other MAC addresses. Its IP address
     may be the same: change it before you start both.
   - **Replace the existing machine**: its content is destroyed. It must be stopped,
     and you type its name. PBO refuses if the machine holds anything that is not in
     the backup, and lists it.
3. Choose the storage: the original one, or one for the whole machine.
4. Read the summary: what will not be restored (excluded volumes, folders and devices
   of the host) is listed there.

The machine is **never started** by PBO. The end of the run gives a link to it in
Proxmox.

If the restore fails or is cancelled, the run says what is left: nothing, or the exact
commands to run. If a machine being replaced had already lost its disks, PBO says that
it is no longer usable: the backup is intact, use "Restore again from this backup".

A message about missing rights: run the command it shows on the Proxmox host, once
([PERMISSIONS.md](PERMISSIONS.md)).

## Direct mode, without PBO

The backups are plain Proxmox files: PBO is not needed to restore them.

### PBO is lost, Proxmox works

Plug the disk in, then on the Proxmox host, as root (the recovery key is the one you
kept when you prepared the disk):

```bash
lsblk -o NAME,SIZE,SERIAL,PARTLABEL,FSTYPE        # the partition whose PARTLABEL starts with "pbo-"
cryptsetup open /dev/sdX1 pbo-recovery            # recovery key, in capitals, with its dashes
mkdir -p /mnt/recovery
mount -o ro /dev/mapper/pbo-recovery /mnt/recovery
ls -lh /mnt/recovery/dump
```

A disk prepared without encryption: skip `cryptsetup`, mount `/dev/sdX1`.

Check the file, then restore it to a **free** number:

```bash
cd /mnt/recovery/dump
sha256sum -c vzdump-qemu-100-<date>.vma.zst.sha256         # if it was verified by PBO

# VM
qmrestore vzdump-qemu-100-<date>.vma.zst <new number> --storage <storage> --unique 1

# container
pct restore <new number> vzdump-lxc-101-<date>.tar.zst --storage <storage> --unique 1
```

Leave `--unique 1` out if the original no longer exists: the machine then keeps its
MAC addresses. Do not add `--force`: it destroys the machine that has this number.

A container with bind mounts, restored as root, gets them back in its configuration:
the folders must exist on this host before it starts.

When you are done:

```bash
cd / && umount /mnt/recovery && cryptsetup close pbo-recovery
```

### The Proxmox host is lost too

Install Proxmox VE, plug the disk in, and do the same. `qmrestore` and `pct` come with
Proxmox. Create storages and bridges with the same names first, or give `--storage`
and change the network card of the machine afterwards.

### Only some files

On any Linux, for a container:

```bash
tar --zstd -tf vzdump-lxc-101-<date>.tar.zst | less
mkdir -p /tmp/files
tar --zstd -xf vzdump-lxc-101-<date>.tar.zst -C /tmp/files ./etc/hosts
```

For a VM, restore it to a new number and read its disk from there.

## PBS mode, after a disaster

### Goal

Recover backups from a dedicated external Proxmox Backup Server datastore disk.

This guide assumes the external disk was prepared by Proxmox Backup Orchestrator as a dedicated PBS datastore disk.

### Scenario

Proxmox and/or PBS has been reinstalled from scratch, but the external USB backup disk is still available.

Important: do not format the disk during restore. The goal is to mount the existing PBS datastore and register it again.

### Example

- datastore: `pbo-wd-wxd2da1l1e7c`
- path: `/mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore`

### Restore Steps

1. Attach the USB disk to the PBS VM.

2. Identify the disk and partition:

   ```bash
   lsblk -f
   ```

   Look for the external disk and its ext4 partition, for example `/dev/sdc1`.

3. Create the expected mount path:

   ```bash
   mkdir -p /mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore
   ```

4. Mount the existing partition:

   ```bash
   mount /dev/sdc1 /mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore
   ```

5. Ensure PBS can read and write the datastore:

   ```bash
   chown backup:backup /mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore
   chmod 750 /mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore
   ```

6. Recreate the PBS datastore entry using the existing datastore data:

   ```bash
   proxmox-backup-manager datastore create pbo-wd-wxd2da1l1e7c /mnt/pbo/WD-WXD2DA1L1E7C/pbs-datastore --reuse-datastore true
   ```

7. Verify snapshots are visible.

   In the PBS UI, open the datastore and check that snapshots appear.

   Or use:

   ```bash
   proxmox-backup-manager datastore list
   proxmox-backup-client snapshot list --repository localhost:pbo-wd-wxd2da1l1e7c
   ```

### Checklist

- USB disk attached to the PBS VM.
- Correct partition identified with `lsblk -f`.
- Existing partition mounted, not formatted.
- Mount path ownership is `backup:backup`.
- Mount path mode is `750`.
- Datastore recreated with `--reuse-datastore true`.
- Snapshots visible in PBS UI or CLI.
