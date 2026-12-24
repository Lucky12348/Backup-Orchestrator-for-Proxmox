// BACKUP_MODE=direct (Phase 8.4): the dialogs, the run modal and the pages are
// the same as in the PBS mode; the sentences that name PBS, its datastores or
// the synchronization are replaced here, once, for every component. Texts that
// only exist in this mode are in `translations.<lang>.direct`.

import type { BackupMode } from "./backupMode";
import { translations, type Language, type TranslationDictionary } from "./i18n.ts";

interface Texts {
  [key: string]: string | Texts;
}

/** Same keys as `translations` (a test checks it). */
export const DIRECT_TEXTS: Record<Language, Texts> = {
  en: {
    jobsV2: {
      deleteText: "{job} will be deleted in Proxmox VE. The backups already made stay on their storage.",
      storage: "Storage",
    },
    runModal: {
      title: { cleanup: "Reading the contents of the disk…" },
      steps: { sync: "Copy", cleanup: "Contents" },
      stepSub: { mount: "on the Proxmox host", sync: "VM & CT copy", cleanup: "backups on the disk" },
      noResources: "The list of VMs and containers appears when the copy starts.",
      cancelConfirm:
        "PBO stops the task in Proxmox, waits until it has really ended, then removes the unfinished file. The machines already copied stay on the disk, which stays mounted.",
      cancelRequestedHint: "The copy in progress is being stopped, then its unfinished file is removed.",
      cancelErrors: { cancel_not_supported: "The run is already ejecting the disk: let it finish." },
    },
    runLog: {
      run_cancelled: "Cancelled by the operator.",
    },
    launch: {
      reuse: "PBO mounts the disk if needed, then Proxmox copies every VM and container to it, one after the other. Nothing already on the disk is erased.",
      firstUse: "PBO mounts the disk if needed, then Proxmox copies every VM and container to it, one after the other. Nothing already on the disk is erased.",
    },
    readiness: {
      disk_too_small: "The disk is too small: {size_gb} GiB, minimum {min_size_gb} GiB.",
      disk_not_prepared: "Prepare this disk before backing up to it.",
      host_agent_outdated: "The host agent is too old: update it (Integrations page).",
      insufficient_space:
        "Not enough space on the disk: about {needed_gib} GiB to copy, from the size of the last copies, {free_gib} GiB free. PBO deletes nothing to make room: use a bigger disk, or delete old backups yourself in Proxmox.",
    },
    disksV2: {
      summary: { pulled: "Pulled out while it was mounted. Plug it back in, then start another backup." },
      rejectReason: { too_small: "Too small: {size}, the minimum is {min} GiB." },
    },
    dashboardV2: {
      infrastructure: "including {n} infrastructure (PBO container)",
    },
    activityV2: {
      summary: {
        backupVersions: "Backup succeeded · {n} machine(s) copied, {size}",
        runCancelled: "Cancelled by the operator",
        unsafeRemoval: "Disk unplugged without eject",
      },
    },
    resourcesV2: {
      info: "Your VMs and containers: protection, last external copy and Proxmox backup job. The PBO container is infrastructure.",
    },
    diskSheet: {
      errors: {
        contents_not_mounted: "The disk is not mounted: mount it to read its contents.",
        contents_unavailable: "Proxmox cannot list the backups of the disk right now.",
      },
    },
  },
  fr: {
    jobsV2: {
      deleteText: "{job} sera supprimée dans Proxmox VE. Les sauvegardes déjà faites restent sur leur stockage.",
      storage: "Stockage",
    },
    runModal: {
      title: { cleanup: "Lecture du contenu du disque…" },
      steps: { sync: "Copie", cleanup: "Contenu" },
      stepSub: { mount: "sur l’hôte Proxmox", sync: "copie des VM et CT", cleanup: "sauvegardes du disque" },
      noResources: "La liste des VM et conteneurs apparaît au début de la copie.",
      cancelConfirm:
        "PBO arrête la tâche dans Proxmox, attend sa fin réelle, puis supprime le fichier incomplet. Les machines déjà copiées restent sur le disque, qui reste monté.",
      cancelRequestedHint: "La copie en cours est arrêtée, puis son fichier incomplet est supprimé.",
      cancelErrors: { cancel_not_supported: "L’exécution éjecte déjà le disque : laissez-la finir." },
    },
    runLog: {
      run_cancelled: "Interrompu par l’utilisateur.",
    },
    launch: {
      reuse: "PBO monte le disque si besoin, puis Proxmox y copie chaque VM et conteneur, l’un après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
      firstUse: "PBO monte le disque si besoin, puis Proxmox y copie chaque VM et conteneur, l’un après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
    },
    readiness: {
      disk_too_small: "Le disque est trop petit : {size_gb} Gio, minimum {min_size_gb} Gio.",
      disk_not_prepared: "Préparez ce disque avant d’y sauvegarder.",
      host_agent_outdated: "L’agent hôte est trop ancien : mettez-le à jour (page Intégrations).",
      insufficient_space:
        "Espace insuffisant sur le disque : environ {needed_gib} Gio à copier d’après la taille des dernières copies, {free_gib} Gio libres. PBO ne supprime rien pour faire de la place : utilisez un disque plus grand, ou supprimez vous-même d’anciennes sauvegardes dans Proxmox.",
    },
    disksV2: {
      summary: { pulled: "Débranché alors qu’il était monté. Rebranchez-le, puis relancez une sauvegarde." },
      rejectReason: { too_small: "Trop petit : {size}, le minimum est de {min} Gio." },
    },
    dashboardV2: {
      infrastructure: "dont {n} d’infrastructure (conteneur PBO)",
    },
    activityV2: {
      summary: {
        backupVersions: "Sauvegarde réussie · {n} machine(s) copiée(s), {size}",
        runCancelled: "Interrompu par l’utilisateur",
        unsafeRemoval: "Disque débranché sans éjection",
      },
    },
    resourcesV2: {
      info: "Vos VM et conteneurs : protection, dernière copie externe et tâche de sauvegarde Proxmox. Le conteneur PBO est une infrastructure.",
    },
    diskSheet: {
      errors: {
        contents_not_mounted: "Le disque n’est pas monté : montez-le pour lire son contenu.",
        contents_unavailable: "Proxmox ne peut pas lister les sauvegardes du disque pour le moment.",
      },
    },
  },
};

function replaced(base: Texts, texts: Texts): Texts {
  const result = { ...base };
  for (const [key, value] of Object.entries(texts)) result[key] = typeof value === "string" ? value : replaced(base[key] as Texts, value);
  return result;
}

const DIRECT = Object.fromEntries(
  (["en", "fr"] as const).map((language) => [language, replaced(translations[language] as unknown as Texts, DIRECT_TEXTS[language])]),
) as unknown as Record<Language, TranslationDictionary>;

export function languageOf(t: TranslationDictionary): Language {
  return t === translations.fr || t === DIRECT.fr ? "fr" : "en";
}

/** The texts of the application for this mode. The objects never change: safe in dependency lists. */
export function dictionary(language: Language, mode: BackupMode): TranslationDictionary {
  return mode === "direct" ? DIRECT[language] : translations[language];
}
