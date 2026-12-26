# Roadmap

What is known to be missing. It is not a promise, and there are no dates.
What was done is in [CHANGELOG.md](CHANGELOG.md).

## For the user

- Several accounts, with roles. Today there is one administrator.
- A second factor at sign-in.
- More than one Proxmox host.
- Restore of a single file from PBO.
- With PBS: restore from a USB disk without the manual steps of
  [RESTORE.md](docs/RESTORE.md).
- Installation from community-scripts: the draft in
  [scripts/community](scripts/community/README.md) was never run.

## In the code

- No test drives a real browser: the screens are rendered and checked without one.
- The end-to-end test does not cover the copy to a USB disk with PBS, because the test
  host has no USB disk to give to a PBS VM ([E2E.md](docs/E2E.md)).
- With a legacy PBS agent, a disk used in coexistence mode (PBO's folder next to other
  files) has no eject: `services/disk_eject.py` accepts dedicated disks only.
- `Makefile` targets `install`, `dev`, `lint` and `test`, and the folders of `packages`,
  are placeholders.
