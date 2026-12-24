// USB handoff failures: the run keeps a stable code as `current_step` and a
// stable English `message` (apps/api/app/services/disk_handoff.py). Pure (node:test).

export const HANDOFF_CODES = [
  "usb_device_not_found",
  "usb_location_not_in_proxmox",
  "disk_not_plugged",
  "usb_device_ambiguous",
] as const;
