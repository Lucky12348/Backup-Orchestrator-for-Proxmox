// BACKUP_MODE=direct (Phase 8.4): the dialogs, the run modal and the pages are
// the same as in the PBS mode; the sentences that name PBS, its datastores or
// the synchronization are replaced here, once, for every component. Texts that
// only exist in this mode are in `translations.<lang>.direct`.

import type { BackupMode } from "./backupMode";
import { translations, type Language, type TranslationDictionary } from "./i18n.ts";

export interface Texts {
  [key: string]: string | Texts;
}

/** Same keys as `translations` (a test checks it). */
export const DIRECT_TEXTS: Record<Language, Texts> = {
  en: {
    menu: { disk: { verify: "Verify the disk" } },
    shell: { palette: { verify: "Verify {disk}" } },
    jobsV2: {
      deleteText: "{job} will be deleted in Proxmox VE. The backups already made stay on their storage.",
      storage: "Storage",
    },
    runModal: {
      title: {
        cleanup: "Applying the retention…",
        verify: "Reading the backups back from the disk…",
        verifyFailed: "The verification could not finish",
        verifyOk: "Verification finished · the backups are complete and readable",
      },
      steps: { sync: "Copy", cleanup: "Retention" },
      stepSub: { mount: "on the Proxmox host", sync: "VM & CT copy", cleanup: "old versions deleted", verify: "read back from the disk" },
      noResources: "The list of VMs and containers appears when the copy starts.",
      cancelConfirm:
        "PBO stops the copy or the verification in progress, waits until it has really ended, then removes the unfinished file if there is one. The finished backups stay on the disk, which stays mounted.",
      cancelRequestedHint: "The task in progress is being stopped. An unfinished file is then removed.",
      cancelErrors: { cancel_not_supported: "The run is already ejecting the disk: let it finish." },
    },
    runLog: {
      run_cancelled: "Cancelled by the operator.",
      verify_requested: "Verification of the copies requested: each one is read back from the disk after the copy.",
    },
    launch: {
      reuse: "PBO mounts the disk if needed, then Proxmox copies every VM and container to it, one after the other. Nothing already on the disk is erased.",
      firstUse: "PBO mounts the disk if needed, then Proxmox copies every VM and container to it, one after the other. Nothing already on the disk is erased.",
      verifyHelp: "Reads each copy back from the disk once (slower): this proves that the archive is complete and readable. Later verifications also prove that it has not changed since.",
      warning: { verify_recommended: "This disk was unplugged without eject: its last backups may be damaged. Verify the disk from its sheet." },
    },
    readiness: {
      disk_too_small: "The disk is too small: {size_gb} GiB, minimum {min_size_gb} GiB.",
      disk_not_prepared: "Prepare this disk before backing up to it.",
      host_agent_outdated: "The host agent is too old: update it (Integrations page).",
      insufficient_space:
        "Not enough space on the disk: about {needed_gib} GiB to copy, from the size of the last copies, {free_gib} GiB free. PBO deletes nothing to make room: use a bigger disk, or delete old backups yourself in Proxmox.",
      verify_recommended: "The disk was unplugged without eject: verify it.",
    },
    planningV2: { kind: { monthly: "Monthly backup" } },
    disksV2: {
      summary: { pulled: "Pulled out while it was mounted. Plug it back in, then verify it." },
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
        verifyOk: "Verification succeeded",
        verifyFailed: "Verification: {reason}",
        verifyRunning: "Verification running…",
      },
    },
    guards: {
      alert: {
        damaged_versions: "{name}: {count} backup(s) that cannot be used. Back these machines up again",
        verify_recommended: "{name} was unplugged without eject: its last backups may be damaged. Plug it back in, then verify the disk",
      },
      action: { damaged_versions: "See" },
    },
    resourcesV2: {
      info: "Your VMs and containers: protection, last external copy and Proxmox backup job. The PBO container is infrastructure.",
    },
    diskSheet: {
      retentionHelp: "Applied after each backup, only to the machines it copied successfully. PBO deletes only the backups it made, never the last good one of a machine.",
      verify: {
        text: "The disk was unplugged {when} while it was mounted. Its last backups may be damaged: verify them.",
        short: "Unplugged without eject: its last backups may be damaged. Verify the disk.",
      },
      errors: {
        contents_not_mounted: "The disk is not mounted: mount it to read its contents.",
        contents_unavailable: "Proxmox cannot list the backups of the disk right now.",
      },
    },
  },
  fr: {
    menu: { disk: { verify: "Vérifier le disque" } },
    shell: { palette: { verify: "Vérifier {disk}" } },
    jobsV2: {
      deleteText: "{job} sera supprimée dans Proxmox VE. Les sauvegardes déjà faites restent sur leur stockage.",
      storage: "Stockage",
    },
    runModal: {
      title: {
        cleanup: "Application de la rétention…",
        verify: "Relecture des sauvegardes depuis le disque…",
        verifyFailed: "La vérification n’a pas pu se terminer",
        verifyOk: "Vérification terminée · les sauvegardes sont complètes et lisibles",
      },
      steps: { sync: "Copie", cleanup: "Rétention" },
      stepSub: { mount: "sur l’hôte Proxmox", sync: "copie des VM et CT", cleanup: "anciennes versions supprimées", verify: "relecture depuis le disque" },
      noResources: "La liste des VM et conteneurs apparaît au début de la copie.",
      cancelConfirm:
        "PBO arrête la copie ou la vérification en cours, attend sa fin réelle, puis supprime le fichier incomplet s’il y en a un. Les sauvegardes terminées restent sur le disque, qui reste monté.",
      cancelRequestedHint: "La tâche en cours s’arrête. Un fichier incomplet est ensuite supprimé.",
      cancelErrors: { cancel_not_supported: "L’exécution éjecte déjà le disque : laissez-la finir." },
    },
    runLog: {
      run_cancelled: "Interrompu par l’utilisateur.",
      verify_requested: "Vérification des copies demandée : chacune est relue depuis le disque après la copie.",
    },
    launch: {
      reuse: "PBO monte le disque si besoin, puis Proxmox y copie chaque VM et conteneur, l’un après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
      firstUse: "PBO monte le disque si besoin, puis Proxmox y copie chaque VM et conteneur, l’un après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
      verifyHelp: "Relit chaque copie une fois depuis le disque (plus long) : cela prouve que l’archive est complète et lisible. Les vérifications suivantes prouvent en plus qu’elle n’a pas changé depuis.",
      warning: { verify_recommended: "Ce disque a été débranché sans éjection : ses dernières sauvegardes sont peut-être abîmées. Vérifiez le disque depuis sa fiche." },
    },
    readiness: {
      disk_too_small: "Le disque est trop petit : {size_gb} Gio, minimum {min_size_gb} Gio.",
      disk_not_prepared: "Préparez ce disque avant d’y sauvegarder.",
      host_agent_outdated: "L’agent hôte est trop ancien : mettez-le à jour (page Intégrations).",
      insufficient_space:
        "Espace insuffisant sur le disque : environ {needed_gib} Gio à copier d’après la taille des dernières copies, {free_gib} Gio libres. PBO ne supprime rien pour faire de la place : utilisez un disque plus grand, ou supprimez vous-même d’anciennes sauvegardes dans Proxmox.",
      verify_recommended: "Le disque a été débranché sans éjection : vérifiez-le.",
    },
    planningV2: { kind: { monthly: "Sauvegarde mensuelle" } },
    disksV2: {
      summary: { pulled: "Débranché alors qu’il était monté. Rebranchez-le, puis vérifiez-le." },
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
        verifyOk: "Vérification réussie",
        verifyFailed: "Vérification : {reason}",
        verifyRunning: "Vérification en cours…",
      },
    },
    guards: {
      alert: {
        damaged_versions: "{name} : {count} sauvegarde(s) inutilisable(s). Sauvegardez à nouveau ces machines",
        verify_recommended: "{name} a été débranché sans éjection : ses dernières sauvegardes sont peut-être abîmées. Rebranchez-le, puis vérifiez le disque",
      },
      action: { damaged_versions: "Voir" },
    },
    resourcesV2: {
      info: "Vos VM et conteneurs : protection, dernière copie externe et tâche de sauvegarde Proxmox. Le conteneur PBO est une infrastructure.",
    },
    diskSheet: {
      retentionHelp: "Appliquée après chaque sauvegarde, seulement aux machines copiées avec succès. PBO ne supprime que ses propres sauvegardes, jamais la dernière bonne d’une machine.",
      verify: {
        text: "Le disque a été débranché {when} alors qu’il était monté. Ses dernières sauvegardes sont peut-être abîmées : vérifiez-les.",
        short: "Débranché sans éjection : ses dernières sauvegardes sont peut-être abîmées. Vérifiez le disque.",
      },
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

const LANGUAGES = new WeakMap<object, Language>([[translations.fr, "fr"], [DIRECT.fr, "fr"]]);

export function languageOf(t: TranslationDictionary): Language {
  return LANGUAGES.get(t) ?? "en";
}

const LAID = new WeakMap<object, WeakMap<object, TranslationDictionary>>();

/** The same dictionary with some texts replaced (the words of a style). Made once: the object never changes. */
export function withWords(base: TranslationDictionary, words: Texts): TranslationDictionary {
  const known = LAID.get(base) ?? new WeakMap<object, TranslationDictionary>();
  LAID.set(base, known);
  let result = known.get(words);
  if (!result) {
    result = replaced(base as unknown as Texts, words) as unknown as TranslationDictionary;
    known.set(words, result);
    LANGUAGES.set(result, languageOf(base));
  }
  return result;
}

/** The texts of the application for this mode. The objects never change: safe in dependency lists. */
export function dictionary(language: Language, mode: BackupMode): TranslationDictionary {
  return mode === "direct" ? DIRECT[language] : translations[language];
}
