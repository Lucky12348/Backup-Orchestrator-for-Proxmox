# Proxmox Backup Orchestrator

Proxmox Backup Orchestrator (PBO) copies the VMs and containers of a Proxmox VE host to USB disks that you rotate and keep somewhere else.

![Overview of PBO: what needs attention, the next backup, each machine with its last backup, the USB disks and the latest tasks](docs/assets/screens/dashboard.png)

- **Back up.** Plug in a disk, choose the machines, start. Or plan it: PBO tells you which disk to plug in, and when.
- **Verify.** PBO can read the copies back and tells you which ones are damaged.
- **Rotate.** Several disks take turns. PBO knows what each one holds, how old it is, and warns you when a disk has waited too long.
- **Eject.** The disk is unmounted before PBO says that you can unplug it.
- **Restore.** A whole machine, under a new number or in place of the existing one.

It also removes old versions with rules that you choose, watches the health of the disks, and sends notifications (ntfy, Gotify, Discord, Telegram, e-mail, webhooks).

> [!WARNING]
> **This is a beta.** Keep your other backups, and try a restore before you rely on PBO.
>
> - **Preparing a disk erases everything on it.** PBO shows what is on the disk and asks you to confirm.
> - **Keep the recovery key of an encrypted disk away from the server**, on paper or in a password manager. PBO shows it once. If the server is lost and you do not have the key, nobody can read the disk.

## Install

You need:

- Proxmox VE 8 or 9;
- a Debian 13 container on it: **unprivileged**, with **nesting** on, 2 CPUs, 2 GiB of memory and an 8 GiB disk;
- a USB disk of 32 GiB or more, plugged into the Proxmox host;
- an Internet connection during the installation.

In the container, as root:

```bash
curl -fsSLO https://github.com/Lucky12348/Backup-Orchestrator-for-Proxmox/releases/download/v1.0.0-beta.1/pbo-install.sh
bash pbo-install.sh --channel beta
```

Then open the address shown at the end, `https://<address of the container>`. The browser warns you about the certificate, because the container made it itself.

A setup wizard does the rest:

1. you create your account;
2. you choose with or without Proxmox Backup Server;
3. you run two commands on the Proxmox host. They install a small agent, which looks after the USB disks;
4. PBO connects to Proxmox by itself, then checks that everything is ready.

Later, PBO tells you when a new version is there and installs it from Settings › About. The full guide is in [Installation](docs/INSTALLATION.md).

## With or without PBS

PBO works with or without Proxmox Backup Server (PBS).

| | Without PBS | With PBS |
| --- | --- | --- |
| Needs | nothing else | PBS 3.3 or later, already installed in a VM of the host |
| Each backup | a complete copy of the machine | only what changed since the last one |
| Room on the disk | more: every version is complete | less: identical data is kept once |
| Reading the disk without PBO | any Proxmox host | a PBS server |
| Encryption of the disk | offered by PBO (LUKS2, on by default) | not done by PBO |
| To maintain | PBO | PBO and a PBS server |

No PBS today and a few machines: choose **without PBS**. PBS already runs, or you want many versions of large machines: choose **with PBS**. The choice is final once the wizard is finished. See the [full comparison](docs/INSTALLATION.md#with-or-without-pbs).

## The interface

It works like the administration tools you know: a tree on the left, tables, and the tasks at the bottom. It is in English and French, light or dark, and it also works on a phone.

![The same overview in dark mode](docs/assets/screens/dashboard-dark.png)

<details>
<summary>More screenshots: a machine, a disk, a phone</summary>

![Page of a machine: its saved versions, the disk that holds each one and where that disk is, and the next backup](docs/assets/screens/resources.png)

![Page of a disk: the machines on it, the tasks, its free space and its health](docs/assets/screens/disk.png)

<img src="docs/assets/screens/phone.png" alt="The overview on a phone: what to do first, then the machines" width="320">

</details>

Four other styles are in Settings › Appearance: Bay, Matrix, Phrase and Classic.

## What PBO does not do

- **One account.** No other users, no roles, no second factor.
- **One Proxmox host.** The other nodes of a cluster are not seen.
- **No restore of a single file.** PBO restores whole machines.
- **USB disks only.** No network share, tape or cloud.
- **One backup at a time.**
- **It does not back up the Proxmox host itself**, and by default it leaves out its own container and the PBS VM. The [disaster recovery](docs/DISASTER_RECOVERY.md) page says what to save.
- **What Proxmox leaves out of a backup is not copied**: bind mounts of containers, and the disks marked "no backup".
- **Without PBS**, a damaged copy cannot be repaired: you delete it and copy the machine again.
- **With PBS**, PBS must run in a VM of the same host. PBO copies the backups already in PBS, it does not replace your backup jobs. It restores from the main PBS datastore; to restore from a USB disk, you follow [manual steps](docs/RESTORE.md).

How far it is tested: the mode without PBS has an [end-to-end test](docs/E2E.md) on a Proxmox test host, with a simulated USB disk. With PBS, that test covers the connection and the restore, not the copy to a USB disk.

## Documentation

- Start: [Installation](docs/INSTALLATION.md) · [Planning](docs/PLANNING.md) · [Notifications](docs/NOTIFICATIONS.md) · [Restore](docs/RESTORE.md)
- Disks: [without PBS](docs/DIRECT_MODE.md) · [with PBS](docs/OPERATIONS.md)
- Look after it: [Maintenance](docs/MAINTENANCE.md) · [Disaster recovery](docs/DISASTER_RECOVERY.md) · [Coverage and Proxmox jobs](docs/PROTECTION.md)
- How it works: [Security](docs/SECURITY.md) · [Permissions](docs/PERMISSIONS.md) · [Architecture](docs/architecture.md)
- [What changed](CHANGELOG.md)

## Help

- A bug or an idea: [open an issue](../../issues/new/choose).
- A security problem: report it in private, see [SECURITY.md](SECURITY.md).
- To take part: [CONTRIBUTING.md](CONTRIBUTING.md).

PBO is an independent project, not made nor endorsed by Proxmox Server Solutions GmbH.

## License

[MIT](LICENSE)
