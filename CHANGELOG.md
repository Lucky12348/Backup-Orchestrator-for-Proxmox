# Changelog

What changes for the person who runs PBO. The newest first.

## Unreleased

## 1.0.0-beta.1

The first public version. It is a beta: keep your other backups, and try a restore before
you rely on it.

### Back up

- Copies the VMs and containers of a Proxmox VE host to USB disks that you rotate.
- Works without Proxmox Backup Server (complete copies made by Proxmox), or with it (only
  what changed). You choose in the setup wizard.
- Encrypts the disks without PBS, with a recovery key for you alone.
- Plans backups on a calendar, with one disk or several that take turns, and tells you
  which disk to plug in.
- Reads the copies back, and says which ones are damaged.
- Removes old versions with your rules. Without PBS, the last good copy of a machine
  always stays.
- Ejects the disk, alone or at the end of a backup.

### Restore

- Restores a whole machine, under a new number or in place of the existing one. PBO never
  starts it for you.
- Without PBS, any Proxmox host can read a disk, even without PBO.

### Follow

- An interface like the administration tools you know: what needs attention first, then the
  machines, the disks and the tasks. A page for each machine, each disk and each task.
- Light and dark, in English and French, also on a phone. Four other styles in Settings.
- Notifications by ntfy, Gotify, Discord, Telegram, e-mail or webhook.
- Watches the room, the health and the age of each disk.
- Says when a disk was unplugged without being ejected, and what to check.

### Install and update

- One script in a Debian 13 container, then a wizard. No API token to copy.
- Updates from Settings, with these notes shown first. A running backup is never cut. If the
  new version does not start, the previous one comes back with its data.
- Automatic updates, off by default.
- If you already use PBO: run `update` by hand once more to get the update button. Your
  installation keeps its mode and its style.

### Known limits

- One account, one Proxmox host, one backup at a time, USB disks only.
- Whole machines only: no restore of a single file.
- The choice with or without PBS is final once the wizard is finished.
- PBO does not back up the Proxmox host itself, nor what Proxmox leaves out of a backup
  (bind mounts, disks marked "no backup").
- Without PBS, each backup is a complete copy, and a damaged copy is deleted and made
  again, not repaired.
- With PBS: version 3.3 or later, in a VM of the same host. PBO does not encrypt the disk,
  and a restore from a USB disk is done by hand.
- With PBS, the copy to a USB disk is not covered by the end-to-end test.
