import type { BackupMode } from "../../backupMode";
import type { Language, TranslationDictionary } from "../../i18n";
import { dictionary, withWords, type Texts } from "../../i18nDirect";

// One word per thing in this style: machine, disk, backup, version, schedule, task,
// check, eject. These texts replace those of i18n.ts and i18nDirect.ts, nothing else.
// Never replace planningV2.form.{autoTitle,sentence,and}: the automatic names of the
// plannings are recognised from them.

const BOTH: Record<Language, Texts> = {
  en: {
    nav: {
      dashboard: "Overview",
      assets: "Machines",
      integrations: "Connections",
      activity: "History",
      planning: "Schedule",
    },
    shell: {
      resources: "Machines",
      view: "Open",
      palette: {
        help: "Type to search machines, disks, tasks, pages and settings, or to start an action. Arrows to move, Enter to open.",
        placeholder: "Search a machine, a disk, a page… or type an action",
        groups: {
          guests: "Machines",
          runs: "Tasks",
        },
        verify: "Check the copies on {disk}",
        restore: "Restore a machine…",
        run: {
          verify: "Check · {disk}",
        },
      },
      search: "Search or start an action…",
    },
    runModal: {
      kind: {
        backup: "Backup",
        verify: "Check",
      },
      title: {
        running: "Backup running",
        verify: "Checking the copies",
        verifyOk: "Check finished, no error found",
        success: "Backup finished, the disk can be unplugged",
        cleanup: "Deleting the old versions",
        cancelled: "Stopped by you",
        repairOk: "Repair finished, the versions were copied again and checked",
        restoreVerify: "Checking the backup before the restore",
        restoreOk: "Machine restored, not started",
        ejectSuccess: "Disk ejected, you can unplug it",
        interrupted: "Stopped: disk unplugged",
      },
      whatHappened: "What was done",
      resources: "Machines",
      cancel: "Stop the backup",
      cancelKind: {
        backup: "Stop the backup",
        verify: "Stop the check",
        repair: "Stop the repair",
        restore: "Stop the restore",
      },
      cancelTitle: {
        backup: "Stop this backup?",
        verify: "Stop this check?",
        repair: "Stop this repair?",
        restore: "Stop this restore?",
      },
      confirmCancel: "Yes, stop",
      cancelRequested: "Stop requested",
      cancelFailed: "It could not be stopped",
      cancelErrors: {
        run_not_running: "This task has already ended.",
      },
      stepCancelled: "stopped",
      open: "Open the task",
      loadFailed: "Cannot load this task.",
      runId: "Task",
      download: "Save the log",
    },
    runLog: {
      run_created: "Backup created, starting now.",
      run_starting: "Backup starting.",
    },
    dashboardV2: {
      title: "Overview",
      lastRunOk: "Last task succeeded · {disk}",
      lastRunFailed: "Last task failed · {disk}",
      lastRunCancelled: "Last task stopped · {disk}",
      todoItem: {
        missed_rotation: "Missed backup: {name}",
      },
      todoAction: {
        missed_rotation: "Open the schedule",
        agent_offline: "Open the connections",
        recent_failure: "Open the task",
      },
      runVerify: "Check · {disk}",
      recentRuns: "Latest tasks",
      noRuns: "No task yet.",
    },
    disksV2: {
      rescan: "Search for disks again",
      rescanDone: "Searched: the list updates by itself.",
      tabs: {
        approved: "Backup disks",
      },
      status: {
        approved: "Plugged in",
        pulled: "Unplugged without ejecting",
        rejected: "Never used",
      },
      summary: {
        new: "PBO does not know this disk. Use it for backups, or ignore it.",
      },
      action: {
        backup: "Back up now",
        follow: "Open the running task",
        followPct: "Open the running task · {pct}%",
        rescan: "Search for disks again",
        unreject: "Allow this disk again",
        approveAnyway: "Use it anyway",
      },
      approval: {
        title: "Use this disk for backups",
        approve: "Erase it and use it",
        alwaysReject: "Never use this disk",
        approved: "{name} is now a backup disk.",
        rejectedToast: "{name} will never be used.",
        rejectConfirmTitle: "Never use this disk?",
        rejectConfirmText: "PBO will not use it, even after you plug it in again. You can change this later.",
        anywayTitle: "Use a disk smaller than the minimum",
        anywayApproved: "{name} is now a backup disk, despite its size.",
      },
      noHistory: "No task on this disk yet.",
      seeAllActivity: "All tasks",
      historyKind: {
        verify: "Check",
      },
      historyStatus: {
        cancelled: "stopped",
      },
      field: {
        slot: "USB port of the virtual machine",
      },
      errors: {
        decision_name_mismatch: "Type the name of the disk exactly.",
        rescan_agent_outdated: "Update the host agent to search for disks from here.",
        rescan_failed: "The search could not start.",
        reactivate_run_active: "A task is using this disk.",
      },
    },
    planningV2: {
      kind: {
        external: "Backup",
        proxmox: "Proxmox backup jobs (read only)",
      },
      proxmoxUnavailable: "Proxmox backup jobs not available: {reason}",
      includeProxmox: "Include the Proxmox backup jobs",
      action: {
        run_now: "Back up now",
        report: "Open the task",
      },
      cancelDone: "This backup will not start.",
      form: {
        rotationHint: "Several disks are used in turn, in the order shown (arrows to change it).",
        chooseGuests: "Choose machines",
        someGuests: "{n} machines selected",
        problem: {
          guests: "Choose at least one machine.",
        },
        which: "On which disks?",
        createTitle: "New schedule",
        editTitle: "Edit the schedule",
        duplicateTitle: "Duplicate the schedule",
        create: "Create the schedule",
      },
      dialog: {
        namePlaceholder: "Weekly backup",
        disks: "Disks",
        noDisk: "No backup disk yet: choose one on the Disks page.",
        vms: "Machines",
        deleteText: "Its past tasks stay in the history.",
        createTitle: "New schedule",
        editTitle: "Edit the schedule",
        duplicateTitle: "Duplicate the schedule",
        deleteTitle: "Delete this schedule?",
        saved: "Schedule saved.",
        deleted: "Schedule deleted.",
      },
      errors: {
        planning_run_active: "A backup of this schedule is running. Wait for its end, or stop it, then delete the schedule.",
        planning_run_not_waiting: "This backup is no longer waiting for an answer.",
        planning_nothing_to_skip: "This schedule has no occurrence to skip.",
      },
      title: "Schedule",
      newPlanning: "New schedule",
      list: {
        title: "My schedules",
        empty: "No schedule yet. A schedule starts the backup by itself on the chosen days, as soon as the disk is plugged in.",
        createFirst: "Create a first schedule",
      },
      subscribeHelp: "Paste this link into Google Calendar, Apple Calendar or Outlook: your schedules update there automatically.",
    },
    confirmDialogs: {
      planningDeleteText: "Its past tasks stay in the history.",
      jobSelectionTitle: "Change the machines of this Proxmox job?",
      jobSelectionText: "The list of machines of {job} is replaced.",
      jobDeleteTitle: "Delete this Proxmox backup job?",
      jobDeleteText: "{job} is deleted from Proxmox for good.",
    },
    activityV2: {
      title: "History",
      info: "Everything PBO did: backups, ejects, disks plugged in and scheduled backups.",
      cleanup: "Delete old entries…",
      cleanupTitle: "Delete the old entries?",
      cleanupText: "Keeps the 10 most recent tasks of each kind and deletes the older ones. Running tasks are kept.",
      cleanupConfirm: "Delete",
      type: {
        verify: "Check",
        detection: "Disk plugged in or out",
        planning: "Schedule",
      },
      loading: "Loading the history…",
      loadFailed: "Cannot load the history.",
      summary: {
        unsafeRemoval: "Disk unplugged without ejecting",
        missed: "Scheduled backup missed ({title})",
        cancelled: "Scheduled backup skipped ({title})",
        to_confirm: "Scheduled backup waiting for your answer ({title})",
        restoreCancelled: "Restore stopped by you",
      },
    },
    resourcesV2: {
      title: "Machines",
      search: "Name or number",
      allTypes: "All types",
      type: {
        vm: "Virtual machine",
        ct: "Container",
      },
      protection: {
        protected: "Backed up",
        unprotected: "Never backed up",
        ignored: "Excluded",
        infrastructure: "Runs PBO",
      },
      col: {
        protection: "Backup",
        job: "Proxmox backup job",
      },
      job: "Proxmox backup job",
      addToJob: "Add to this Proxmox job",
      removeFromJob: "Remove from this Proxmox job",
      ignore: "Exclude from the backups",
      include: "Include in the backups",
      done: "Done. Machines changed: {n}.",
      empty: "No machine yet: read them from Proxmox on the Connections page.",
      noMatch: "No machine matches these filters.",
      selected: "Selected: {n}",
      moreDisks: "+{n} more",
    },
    integrationsV2: {
      title: "Connections",
      sync: "Read again",
      field: {
        lastSync: "Last read",
      },
      reconfigure: "Set up again…",
      update: {
        status: {
          busy: "postponed (a task is running)",
        },
      },
    },
    settingsV2: {
      homePages: {
        dashboard: "Overview",
        activity: "History",
        resources: "Machines",
        planning: "Schedule",
      },
      sections: {
        retention: "History",
      },
      defaultVerify: "Check the copies after each backup",
      defaultRetention: "Versions kept on new disks",
      defaultRetentionHelp: "For the disks without a setting of their own (0 = not used).",
      staleDaysHelp: "A disk without a backup for this long shows in the Overview and sends a notification.",
      minSizeHint: "Smaller disks are set aside; you can still use one.",
      history: "Past tasks",
      logsHelp: "The task stays (state, times, message); only its detailed log is deleted.",
      logsKeep: "Keep them with the task",
      preview: "With these values: {runs} tasks and {logs} detailed logs would be deleted at the next daily cleanup.",
      protectedHelp: "Never deleted: a running task, the latest task and the latest backup of each disk, and every task of a disk with an open alert.",
      agentsLink: "Open the connections",
      timezoneHelp: "Schedules, quiet hours, daily summaries and the daily tasks use it.",
    },
    notificationsV2: {
      presetHelp: {
        essential: "Failures, disks to look at or to plug in, agents and services that do not answer.",
      },
      groups: {
        runs: "Tasks",
        disks: "Disks",
      },
      eventLabels: {
        verify_failed: "Check failed",
        disk_to_plug: "Disk to plug in for a scheduled backup",
        rotation_missed: "Scheduled backup missed (disk absent)",
      },
    },
    menu: {
      disk: {
        verify: "Check the copies",
        open: "Open the disk",
        rename: "Name, colour, place…",
        ejectRunningHint: "Possible at the end of the task.",
        hideText: "PBO stops listing it and no longer tells you when it is plugged in. No schedule uses it any more. The Disks page still lists it under “Hidden”.",
      },
      run: {
        open: "Open the task",
        follow: "Open the running task",
        download: "Save the log",
        relaunch: {
          backup: "Back up again…",
          verify: "Check again",
          repair: "Repair again",
          eject: "Eject again…",
        },
      },
      event: {
        runNow: "Back up now",
        openJob: "Open the Proxmox backup job",
        skip: "Skip the next backup",
        skipTitle: "Skip the next backup of “{title}”?",
        nothingToSkip: "No backup to come",
        lastRun: "Open the last task",
        noRun: "No task yet",
        disableText: "No backup starts from this schedule until it is enabled again. Nothing is deleted.",
        addHere: "Add a schedule here",
        inactive: "The schedule is inactive",
      },
      resource: {
        protect: "Add to {job}",
        noJob: "Add to a Proxmox job (none can be edited)",
        ignoreTitle: "Exclude {name} from the backups?",
        ignoreText: "PBO no longer tells you when it has no backup. Its versions stay on the disks. You can include it again at any time.",
        unprotectText: "Proxmox no longer backs it up with this job: it may stay without a recent backup.",
        versions: "Versions: {n}",
      },
      job: {
        runNowText: "Proxmox backs up the machines of this job now, with its settings (storage, mode, versions kept). The schedule does not change.",
        started: "“{job}” started in Proxmox.",
        finished: "“{job}” finished.",
        failed: "“{job}” failed in Proxmox.",
        errors: {
          pve_permission_missing: "PBO's Proxmox token cannot start a backup (VM.Backup, Datastore.AllocateSpace). Set up Proxmox VE again on the Connections page to grant them.",
          job_nothing_selected: "This job contains no machine.",
          job_node_unknown: "The Proxmox node of this job is not known.",
          job_not_found: "This Proxmox job no longer exists.",
        },
      },
    },
    jobsV2: {
      title: "Proxmox backup jobs",
      create: "New Proxmox backup job…",
      createTitle: "New Proxmox backup job",
      editTitle: "Edit the Proxmox backup job",
      selectionTitle: "Machines of the job",
      createAction: "Create",
      empty: "Proxmox has no backup job.",
      guests: "{n} machines",
      deleteTitle: "Delete this Proxmox backup job?",
      deleted: "{job}: deleted.",
      saved: "Proxmox backup job saved.",
      guestsTitle: "Machines ({n})",
    },
    diskSheet: {
      open: "Open the disk",
      identity: "Name, colour, place",
      edit: "Edit the name, the colour, the place and the photo",
      locationShown: "Place: {location}",
      location: "Place, when it is unplugged",
      refresh: "Read the disk again",
      retention: "Versions kept on this disk",
      keepLast: "Latest versions of each machine",
      verify: {
        title: "Unplugged without ejecting",
        now: "Check now",
        requiredTitle: "This disk must be checked",
        failedTitle: "The check found errors",
        needsPlug: "Plug the disk in to check it.",
        action: "Check the copies",
      },
      repair: {
        lostUnknown: "see the page of the disk",
      },
      errors: {
        retention_invalid: "Versions kept: whole numbers from 1 to 1000, at least one.",
        run_active: "A task is already running.",
      },
      smart: {
        ok: "Good",
        none: "Not read yet",
      },
    },
    guards: {
      action: {
        verify_failed: "Open the disk",
        pbs_config_recoverable: "Open the disk",
        pbs_conflict: "Open the disk",
        usage_critical: "Open the disk",
        usage_warning: "Open the disk",
        smart_danger: "Open the disk",
        smart_warning: "Open the disk",
        usb2_slow: "Open the disk",
        rotation_stale: "Open the disk",
        verify_required: "Check the copies",
        verify_recommended: "Check the copies",
      },
      badge: {
        verify_required: "To be checked",
        verify_recommended: "To be checked",
        verify_failed: "Errors found",
      },
    },
    launch: {
      verify: "Check the copies after the backup",
      warning: {
        pbs_guest_agent_missing: "The QEMU guest agent of the PBS virtual machine ({vmid}) does not answer: PBO cannot check what a disk pulled out left behind. The backup can still start. To turn it on:",
      },
    },
    apiErrors: {
      update_in_progress: "PBO is about to be updated: nothing new starts until it is over. Open Settings, About, to follow it.",
    },
    error: "Cannot load the data.",
    loading: "Loading…",
    restore: {
      intro: "Puts a machine back in Proxmox from one of its versions. PBO never starts it.",
      verified: "checked",
      neverVerified: "never checked",
      reasons: {
        needs_root: "This virtual machine uses devices of the host: Proxmox only lets root restore it.",
      },
      run: {
        open: "Open it in Proxmox",
      },
    },
    restorePbs: {
      byHand: "On a USB disk: not from PBO, but by hand",
    },
    direct: {
      run: {
        partial: "Backup finished, some machines were not copied",
        verifyDamaged: "Check finished, damaged copies found",
      },
      verify: {
        result: {
          ok: "checked",
          unverified: "not checked",
        },
      },
      machine: {
        permission: "PBO's Proxmox token lacks a privilege: set up Proxmox VE again on the Connections page",
      },
      allGuests: "All your machines",
    },
    datastoresV2: {
      missing: "The source datastore {name} no longer exists on PBS: schedules are blocked.",
      chooseText: "The datastore {name} no longer exists on PBS. Choose the one to back up from: the setting and the schedules that used it are updated.",
    },
    planning: "Schedule",
  },
  fr: {
    nav: {
      dashboard: "Vue d’ensemble",
      assets: "Machines",
      integrations: "Connexions",
      activity: "Historique",
      planning: "Planification",
    },
    shell: {
      resources: "Machines",
      view: "Ouvrir",
      palette: {
        help: "Tapez pour chercher des machines, disques, tâches, pages et réglages, ou pour lancer une action. Flèches pour se déplacer, Entrée pour ouvrir.",
        placeholder: "Chercher une machine, un disque, une page… ou une action",
        groups: {
          guests: "Machines",
          runs: "Tâches",
        },
        verify: "Vérifier les copies de {disk}",
        restore: "Restaurer une machine…",
        run: {
          verify: "Vérification · {disk}",
        },
      },
      search: "Rechercher ou lancer une action…",
    },
    runModal: {
      kind: {
        backup: "Sauvegarde",
        verify: "Vérification",
      },
      title: {
        running: "Sauvegarde en cours",
        verify: "Vérification des copies en cours",
        verifyOk: "Vérification terminée, aucune erreur trouvée",
        success: "Sauvegarde terminée, le disque peut être débranché",
        cleanup: "Suppression des versions en trop",
        cancelled: "Arrêtée par vous",
        repairOk: "Réparation terminée, versions recopiées et vérifiées",
        restoreVerify: "Vérification de la sauvegarde avant la restauration",
        restoreOk: "Machine restaurée, non démarrée",
        ejectSuccess: "Disque éjecté, vous pouvez le débrancher",
        interrupted: "Interrompue : disque débranché",
      },
      whatHappened: "Ce qui a été fait",
      resources: "Machines",
      cancel: "Arrêter la sauvegarde",
      cancelKind: {
        backup: "Arrêter la sauvegarde",
        verify: "Arrêter la vérification",
        repair: "Arrêter la réparation",
        restore: "Arrêter la restauration",
      },
      cancelTitle: {
        backup: "Arrêter cette sauvegarde ?",
        verify: "Arrêter cette vérification ?",
        repair: "Arrêter cette réparation ?",
        restore: "Arrêter cette restauration ?",
      },
      confirmCancel: "Oui, arrêter",
      cancelRequested: "Arrêt demandé",
      cancelFailed: "L’arrêt a échoué",
      cancelErrors: {
        run_not_running: "Cette tâche est déjà terminée.",
      },
      stepCancelled: "arrêtée",
      open: "Ouvrir la tâche",
      loadFailed: "Impossible de charger cette tâche.",
      runId: "Tâche",
      download: "Enregistrer le journal",
    },
    runLog: {
      run_created: "Sauvegarde créée, démarrage imminent.",
      run_starting: "Démarrage de la sauvegarde.",
    },
    dashboardV2: {
      title: "Vue d’ensemble",
      lastRunOk: "Dernière tâche réussie · {disk}",
      lastRunFailed: "Dernière tâche en échec · {disk}",
      lastRunCancelled: "Dernière tâche arrêtée · {disk}",
      todoItem: {
        missed_rotation: "Sauvegarde manquée : {name}",
      },
      todoAction: {
        missed_rotation: "Ouvrir la planification",
        agent_offline: "Ouvrir les connexions",
        recent_failure: "Ouvrir la tâche",
      },
      runVerify: "Vérification · {disk}",
      recentRuns: "Dernières tâches",
      noRuns: "Aucune tâche pour l’instant.",
    },
    disksV2: {
      rescan: "Rechercher à nouveau les disques",
      rescanDone: "Recherche lancée : la liste se met à jour toute seule.",
      tabs: {
        approved: "Disques de sauvegarde",
      },
      status: {
        approved: "Branché",
        pulled: "Débranché sans éjection",
        rejected: "Jamais utilisé",
      },
      summary: {
        new: "PBO ne connaît pas ce disque. Utilisez-le pour les sauvegardes, ou ignorez-le.",
      },
      action: {
        backup: "Sauvegarder maintenant",
        follow: "Ouvrir la tâche en cours",
        followPct: "Ouvrir la tâche en cours · {pct} %",
        rescan: "Rechercher à nouveau les disques",
        unreject: "Autoriser à nouveau ce disque",
        approveAnyway: "L’utiliser quand même",
      },
      approval: {
        title: "Utiliser ce disque pour les sauvegardes",
        approve: "L’effacer et l’utiliser",
        alwaysReject: "Ne jamais utiliser ce disque",
        approved: "{name} est maintenant un disque de sauvegarde.",
        rejectedToast: "{name} ne sera jamais utilisé.",
        rejectConfirmTitle: "Ne jamais utiliser ce disque ?",
        rejectConfirmText: "PBO ne l’utilisera pas, même après un rebranchement. Vous pourrez revenir sur ce choix.",
        anywayTitle: "Utiliser un disque plus petit que le minimum",
        anywayApproved: "{name} est maintenant un disque de sauvegarde, malgré sa taille.",
      },
      noHistory: "Aucune tâche sur ce disque pour l’instant.",
      seeAllActivity: "Toutes les tâches",
      historyKind: {
        verify: "Vérification",
      },
      historyStatus: {
        cancelled: "arrêtée",
      },
      field: {
        slot: "Port USB de la machine virtuelle",
      },
      errors: {
        decision_name_mismatch: "Tapez exactement le nom du disque.",
        rescan_agent_outdated: "Mettez à jour l’agent hôte pour rechercher les disques d’ici.",
        rescan_failed: "La recherche n’a pas pu démarrer.",
        reactivate_run_active: "Une tâche utilise ce disque.",
      },
    },
    planningV2: {
      kind: {
        external: "Sauvegarde",
        proxmox: "Tâches Proxmox (lecture seule)",
      },
      proxmoxUnavailable: "Tâches Proxmox indisponibles : {reason}",
      includeProxmox: "Inclure les tâches Proxmox",
      action: {
        run_now: "Sauvegarder maintenant",
        report: "Ouvrir la tâche",
      },
      cancelDone: "Cette sauvegarde ne démarrera pas.",
      form: {
        rotationHint: "Plusieurs disques sont utilisés à tour de rôle, dans l’ordre affiché (flèches pour le changer).",
        chooseGuests: "Choisir des machines",
        someGuests: "{n} machines choisies",
        problem: {
          guests: "Choisissez au moins une machine.",
        },
        which: "Sur quels disques ?",
        createTitle: "Nouvelle planification",
        editTitle: "Modifier la planification",
        duplicateTitle: "Dupliquer la planification",
        create: "Créer la planification",
      },
      dialog: {
        namePlaceholder: "Sauvegarde de la semaine",
        disks: "Disques",
        noDisk: "Aucun disque de sauvegarde : choisissez-en un dans la page Disques.",
        vms: "Machines",
        deleteText: "Ses tâches passées restent dans l’historique.",
        createTitle: "Nouvelle planification",
        editTitle: "Modifier la planification",
        duplicateTitle: "Dupliquer la planification",
        deleteTitle: "Supprimer cette planification ?",
        saved: "Planification enregistrée.",
        deleted: "Planification supprimée.",
      },
      errors: {
        planning_run_active: "Une sauvegarde de cette planification est en cours. Attendez la fin, ou arrêtez-la, puis supprimez la planification.",
        planning_run_not_waiting: "Cette sauvegarde n’attend plus de réponse.",
        planning_nothing_to_skip: "Cette planification n'a aucune occurrence à sauter.",
      },
      title: "Planification",
      newPlanning: "Nouvelle planification",
      list: {
        title: "Mes planifications",
        empty: "Aucune planification. Une planification lance la sauvegarde toute seule les jours choisis, dès que le disque est branché.",
        createFirst: "Créer une première planification",
      },
      subscribeHelp: "Collez ce lien dans Google Agenda, Apple Calendrier ou Outlook : vos planifications s'y mettent à jour automatiquement.",
    },
    confirmDialogs: {
      planningDeleteText: "Ses tâches passées restent dans l’historique.",
      jobSelectionTitle: "Changer les machines de cette tâche Proxmox ?",
      jobSelectionText: "La liste des machines de {job} est remplacée.",
      jobDeleteTitle: "Supprimer cette tâche Proxmox ?",
      jobDeleteText: "{job} : supprimée de Proxmox définitivement.",
    },
    activityV2: {
      title: "Historique",
      info: "Tout ce que PBO a fait : sauvegardes, éjections, disques branchés et sauvegardes planifiées.",
      cleanup: "Supprimer les anciennes entrées…",
      cleanupTitle: "Supprimer les anciennes entrées ?",
      cleanupText: "Garde les 10 tâches les plus récentes de chaque type et supprime les plus anciennes. Les tâches en cours sont conservées.",
      cleanupConfirm: "Supprimer",
      type: {
        verify: "Vérification",
        detection: "Disque branché ou débranché",
        planning: "Planification",
      },
      loading: "Chargement de l’historique…",
      loadFailed: "Impossible de charger l’historique.",
      summary: {
        unsafeRemoval: "Disque débranché sans éjection",
        missed: "Sauvegarde planifiée manquée ({title})",
        cancelled: "Sauvegarde planifiée non faite ({title})",
        to_confirm: "Sauvegarde planifiée en attente de votre réponse ({title})",
        restoreCancelled: "Restauration arrêtée par vous",
      },
    },
    resourcesV2: {
      title: "Machines",
      search: "Nom ou numéro",
      allTypes: "Tous les types",
      type: {
        vm: "Machine virtuelle",
        ct: "Conteneur",
      },
      protection: {
        protected: "Sauvegardée",
        unprotected: "Jamais sauvegardée",
        ignored: "Exclue",
        infrastructure: "Fait tourner PBO",
      },
      col: {
        protection: "Sauvegarde",
        job: "Tâche Proxmox",
      },
      job: "Tâche Proxmox",
      addToJob: "Ajouter à cette tâche Proxmox",
      removeFromJob: "Retirer de cette tâche Proxmox",
      ignore: "Exclure des sauvegardes",
      include: "Inclure dans les sauvegardes",
      done: "C’est fait. Machines modifiées : {n}.",
      empty: "Aucune machine : lisez-les dans Proxmox depuis la page Connexions.",
      noMatch: "Aucune machine ne correspond à ces filtres.",
      selected: "Machines sélectionnées : {n}",
      moreDisks: "+{n} autres",
    },
    integrationsV2: {
      title: "Connexions",
      sync: "Lire à nouveau",
      field: {
        lastSync: "Dernière lecture",
      },
      reconfigure: "Configurer à nouveau…",
      update: {
        status: {
          busy: "reportée (tâche en cours)",
        },
      },
    },
    settingsV2: {
      homePages: {
        dashboard: "Vue d’ensemble",
        activity: "Historique",
        resources: "Machines",
        planning: "Planification",
      },
      sections: {
        retention: "Historique",
      },
      defaultVerify: "Vérifier les copies après chaque sauvegarde",
      defaultRetention: "Versions gardées sur les nouveaux disques",
      defaultRetentionHelp: "Pour les disques sans réglage propre (0 = non utilisé).",
      staleDaysHelp: "Un disque sans sauvegarde depuis ce délai apparaît dans la Vue d’ensemble et envoie une notification.",
      minSizeHint: "Les disques plus petits sont mis de côté ; vous pouvez quand même en utiliser un.",
      history: "Tâches passées",
      logsHelp: "La tâche reste (état, heures, message) ; seul son journal détaillé est supprimé.",
      logsKeep: "Les garder avec la tâche",
      preview: "Avec ces valeurs : {runs} tâches et {logs} journaux détaillés seraient supprimés au prochain nettoyage quotidien.",
      protectedHelp: "Jamais supprimés : une tâche en cours, la dernière tâche et la dernière sauvegarde de chaque disque, et toutes les tâches d’un disque avec une alerte ouverte.",
      agentsLink: "Ouvrir les connexions",
      timezoneHelp: "Utilisé par les planifications, les heures calmes, les résumés quotidiens et les tâches quotidiennes.",
    },
    notificationsV2: {
      presetHelp: {
        essential: "Échecs, disques à surveiller ou à brancher, agents et services qui ne répondent pas.",
      },
      groups: {
        runs: "Tâches",
        disks: "Disques",
      },
      eventLabels: {
        verify_failed: "Vérification en échec",
        disk_to_plug: "Disque à brancher pour une sauvegarde planifiée",
        rotation_missed: "Sauvegarde planifiée manquée (disque absent)",
      },
    },
    menu: {
      disk: {
        verify: "Vérifier les copies",
        open: "Ouvrir le disque",
        rename: "Nom, couleur, lieu…",
        ejectRunningHint: "Possible à la fin de la tâche.",
        hideText: "PBO ne le liste plus et ne signale plus son branchement. Aucune planification ne l’utilise plus. La page Disques le garde sous « Masqués ».",
      },
      run: {
        open: "Ouvrir la tâche",
        follow: "Ouvrir la tâche en cours",
        download: "Enregistrer le journal",
        relaunch: {
          backup: "Sauvegarder à nouveau…",
          verify: "Vérifier à nouveau",
          repair: "Réparer à nouveau",
          eject: "Éjecter à nouveau…",
        },
      },
      event: {
        runNow: "Sauvegarder maintenant",
        openJob: "Ouvrir la tâche Proxmox",
        skip: "Sauter la prochaine sauvegarde",
        skipTitle: "Sauter la prochaine sauvegarde de « {title} » ?",
        nothingToSkip: "Aucune sauvegarde à venir",
        lastRun: "Ouvrir la dernière tâche",
        noRun: "Aucune tâche pour l’instant",
        disableText: "Aucune sauvegarde ne démarre depuis cette planification tant qu’elle n’est pas réactivée. Rien n’est supprimé.",
        addHere: "Ajouter une planification ici",
        inactive: "La planification est inactive",
      },
      resource: {
        protect: "Ajouter à {job}",
        noJob: "Ajouter à une tâche Proxmox (aucune modifiable)",
        ignoreTitle: "Exclure {name} des sauvegardes ?",
        ignoreText: "PBO ne signale plus qu’elle n’a pas de sauvegarde. Ses versions restent sur les disques. Vous pouvez l’inclure à nouveau quand vous voulez.",
        unprotectText: "Proxmox ne la sauvegarde plus avec cette tâche : elle peut rester sans sauvegarde récente.",
        versions: "Versions : {n}",
      },
      job: {
        runNowText: "Proxmox sauvegarde maintenant les machines de cette tâche, avec ses réglages (stockage, mode, versions gardées). Son horaire ne change pas.",
        started: "« {job} » : démarrée dans Proxmox.",
        finished: "« {job} » : terminée.",
        failed: "« {job} » : échec dans Proxmox.",
        errors: {
          pve_permission_missing: "Le jeton Proxmox de PBO ne peut pas lancer de sauvegarde (VM.Backup, Datastore.AllocateSpace). Configurez à nouveau Proxmox VE dans la page Connexions pour les accorder.",
          job_nothing_selected: "Cette tâche ne contient aucune machine.",
          job_node_unknown: "Le nœud Proxmox de cette tâche n’est pas connu.",
          job_not_found: "Cette tâche Proxmox n’existe plus.",
        },
      },
    },
    jobsV2: {
      title: "Tâches de sauvegarde Proxmox",
      create: "Nouvelle tâche Proxmox…",
      createTitle: "Nouvelle tâche de sauvegarde Proxmox",
      editTitle: "Modifier la tâche Proxmox",
      selectionTitle: "Machines de la tâche",
      createAction: "Créer",
      empty: "Proxmox n’a aucune tâche de sauvegarde.",
      guests: "{n} machines",
      deleteTitle: "Supprimer cette tâche Proxmox ?",
      deleted: "{job} : supprimée.",
      saved: "Tâche Proxmox enregistrée.",
      guestsTitle: "Machines ({n})",
    },
    diskSheet: {
      open: "Ouvrir le disque",
      identity: "Nom, couleur, lieu",
      edit: "Modifier le nom, la couleur, le lieu et la photo",
      locationShown: "Lieu : {location}",
      location: "Lieu, quand il est débranché",
      refresh: "Lire à nouveau le disque",
      retention: "Versions gardées sur ce disque",
      keepLast: "Dernières versions de chaque machine",
      verify: {
        title: "Débranché sans éjection",
        now: "Vérifier maintenant",
        requiredTitle: "Ce disque doit être vérifié",
        failedTitle: "La vérification a trouvé des erreurs",
        needsPlug: "Branchez le disque pour le vérifier.",
        action: "Vérifier les copies",
      },
      repair: {
        lostUnknown: "voir la page du disque",
      },
      errors: {
        retention_invalid: "Versions gardées : nombres entiers de 1 à 1000, au moins un.",
        run_active: "Une tâche est déjà en cours.",
      },
      smart: {
        ok: "Bonne",
        none: "Pas encore lue",
      },
    },
    guards: {
      action: {
        verify_failed: "Ouvrir le disque",
        pbs_config_recoverable: "Ouvrir le disque",
        pbs_conflict: "Ouvrir le disque",
        usage_critical: "Ouvrir le disque",
        usage_warning: "Ouvrir le disque",
        smart_danger: "Ouvrir le disque",
        smart_warning: "Ouvrir le disque",
        usb2_slow: "Ouvrir le disque",
        rotation_stale: "Ouvrir le disque",
        verify_required: "Vérifier les copies",
        verify_recommended: "Vérifier les copies",
      },
      badge: {
        verify_required: "À vérifier",
        verify_recommended: "À vérifier",
        verify_failed: "Erreurs trouvées",
      },
    },
    launch: {
      verify: "Vérifier les copies après la sauvegarde",
      warning: {
        pbs_guest_agent_missing: "L’agent invité QEMU de la machine virtuelle PBS ({vmid}) ne répond pas : PBO ne peut pas vérifier ce qu’un disque arraché a laissé. La sauvegarde reste possible. Pour l’activer :",
      },
    },
    apiErrors: {
      update_in_progress: "PBO va être mis à jour : rien de nouveau ne démarre avant la fin. Ouvrez Réglages, À propos, pour la suivre.",
    },
    error: "Impossible de charger les données.",
    loading: "Chargement…",
    restore: {
      intro: "Remet une machine dans Proxmox à partir d’une de ses versions. PBO ne la démarre jamais.",
      verified: "vérifiée",
      neverVerified: "jamais vérifiée",
      reasons: {
        needs_root: "Cette machine virtuelle utilise des périphériques de l’hôte : Proxmox ne laisse que root la restaurer.",
      },
      run: {
        open: "L’ouvrir dans Proxmox",
      },
    },
    restorePbs: {
      byHand: "Sur un disque USB : pas depuis PBO, mais à la main",
    },
    direct: {
      run: {
        partial: "Sauvegarde terminée, des machines n’ont pas été copiées",
        verifyDamaged: "Vérification terminée, copies abîmées trouvées",
      },
      verify: {
        result: {
          ok: "vérifiée",
          unverified: "non vérifiée",
        },
      },
      machine: {
        permission: "il manque un droit au jeton Proxmox de PBO : configurez à nouveau Proxmox VE dans la page Connexions",
      },
      allGuests: "Toutes vos machines",
    },
    datastoresV2: {
      missing: "Le datastore source {name} n'existe plus sur PBS : les planifications sont bloquées.",
      chooseText: "Le datastore {name} n'existe plus sur PBS. Choisissez celui à sauvegarder : le réglage et les planifications qui l'utilisaient sont mis à jour.",
    },
    planning: "Planification",
  },
};

/** What only one of the two modes says. */
const OF_MODE: Record<BackupMode, Record<Language, Texts>> = {
  direct: {
    en: {
      runModal: {
        title: {
          verifyFailed: "The check could not finish",
        },
        noResources: "The list of machines appears when the copy starts.",
        cancelErrors: {
          cancel_not_supported: "The task is already ejecting the disk: let it finish.",
        },
        cancelConfirm: "PBO stops what is in progress, waits until it has really ended, then deletes the unfinished file if there is one. The finished backups stay on the disk.",
      },
      guards: {
        action: {
          damaged_versions: "Open the disk",
        },
        alert: {
          verify_recommended: "{name} was unplugged without ejecting: its last copies may be damaged. Plug it in again, then check them",
          damaged_versions: "{name}: damaged backups ({count}). Back these machines up again",
        },
        badge: {
          damaged_versions: "Damaged backups: {count}",
        },
      },
      restore: {
        toReplaceHelp: "Its current content is destroyed. The backup is checked in full first.",
        readFirst: "This version was never checked: PBO checks it in full first. This can take a long time.",
        failure: {
          restore_copy_unverified: "the version could not be checked, nothing was restored",
        },
      },
      runLog: {
        restore_already_verified: "Version already checked, without error: it is not checked again.",
        restore_copy_unverified: "The version of {guest} could not be checked: nothing was restored.",
        read_back_start: "Checking {guest} ({n}/{total}): {file}",
        verify_requested: "Check requested: each copy is read from the disk after the backup.",
        retention_applying: "Deleting the versions beyond those kept: {options}.",
        retention_deleted: "Deleted, not one of the versions kept: {file}",
        retention_result: "Versions kept: {kept}. Deleted: {removed}.",
        read_back_ok: "{guest} checked: complete and readable ({size_bytes} in {seconds} s).",
        disk_pulled_during_verify: "Stopped: the disk was unplugged during the check. Nothing is concluded about the backup being checked.",
        disk_pulled_during_copy: "Stopped: the disk was unplugged during the copy. The machine being copied is not backed up; its unfinished file is deleted the next time the disk is plugged in.",
        disk_pulled_after_copy: "Stopped: the disk was unplugged before it was ejected. The last copies are not guaranteed: plug it in again, then check its copies.",
      },
      disksV2: {
        summary: {
          pulled: "Unplugged while it was in use. Plug it in again, then check its copies.",
        },
      },
      launch: {
        reuse: "PBO opens the disk if needed, then Proxmox copies the machines to it, one after the other. Nothing already on the disk is erased.",
        firstUse: "PBO opens the disk if needed, then Proxmox copies the machines to it, one after the other. Nothing already on the disk is erased.",
        verifyHelp: "PBO reads each copy from the disk (slower): this proves that it is complete and readable.",
        warning: {
          verify_recommended: "This disk was unplugged without ejecting: its last copies may be damaged. Check them from the page of the disk.",
        },
      },
      diskSheet: {
        verify: {
          text: "The disk was unplugged {when} while it was in use. Its last copies may be damaged: check them.",
        },
      },
      activityV2: {
        summary: {
          verifyOk: "Check finished, no error",
          verifyFailed: "Check: {reason}",
          verifyRunning: "Check running…",
          runCancelled: "Stopped by you",
          backupVersions: "Backup finished · machines copied: {n}, {size}",
        },
      },
      direct: {
        failure: {
          disk_pulled: "the disk was unplugged",
        },
        run: {
          read: "{size} read",
          reading: "Checking {n} of {total}: {guest}",
        },
        verify: {
          damagedTitle: "Damaged backups on this disk: {n}",
          help: "Reads every backup PBO made on this disk and compares it with its fingerprint. A backup without a fingerprint is tested, then gets one. This can take hours; you can stop it.",
          count: "damaged: {n}",
        },
        launch: {
          estimate: "About {needed} to copy, from the size of the last copies (machines: {count}) · {free} free.",
          estimateMax: "At most {needed} to copy (machines: {count}) · {free} free. A machine never backed up counts for the full size of its disks; the copy is usually much smaller.",
        },
        foreign: "not made by PBO: {n}",
        retention: {
          some: "With this setting, the next successful backup will delete {n} old backups: {groups}.",
        },
      },
    },
    fr: {
      runModal: {
        title: {
          verifyFailed: "La vérification n’a pas pu se terminer",
        },
        noResources: "La liste des machines apparaît au début de la copie.",
        cancelErrors: {
          cancel_not_supported: "La tâche éjecte déjà le disque : laissez-la finir.",
        },
        cancelConfirm: "PBO arrête ce qui est en cours, attend la fin réelle, puis supprime le fichier incomplet s’il y en a un. Les sauvegardes terminées restent sur le disque.",
      },
      guards: {
        action: {
          damaged_versions: "Ouvrir le disque",
        },
        alert: {
          verify_recommended: "{name} a été débranché sans éjection : ses dernières copies sont peut-être abîmées. Rebranchez-le, puis vérifiez-les",
          damaged_versions: "{name} : sauvegardes abîmées ({count}). Sauvegardez à nouveau ces machines",
        },
        badge: {
          damaged_versions: "Sauvegardes abîmées : {count}",
        },
      },
      restore: {
        toReplaceHelp: "Son contenu actuel est détruit. La sauvegarde est d’abord vérifiée en entier.",
        readFirst: "Cette version n’a jamais été vérifiée : PBO la vérifie d’abord en entier. Cela peut être long.",
        failure: {
          restore_copy_unverified: "la version n’a pas pu être vérifiée, rien n’a été restauré",
        },
      },
      runLog: {
        restore_already_verified: "Version déjà vérifiée, sans erreur : elle n’est pas vérifiée à nouveau.",
        restore_copy_unverified: "La version de {guest} n’a pas pu être vérifiée : rien n’a été restauré.",
        read_back_start: "Vérification de {guest} ({n}/{total}) : {file}",
        verify_requested: "Vérification demandée : chaque copie est lue depuis le disque après la sauvegarde.",
        retention_applying: "Suppression des versions en trop : {options}.",
        retention_deleted: "Supprimée, elle ne fait plus partie des versions gardées : {file}",
        retention_result: "Versions gardées : {kept}. Supprimées : {removed}.",
        read_back_ok: "{guest} vérifiée : complète et lisible ({size_bytes} en {seconds} s).",
        disk_pulled_during_verify: "Interrompue : le disque a été débranché pendant la vérification. Rien n’est conclu sur la sauvegarde en cours de vérification.",
        disk_pulled_during_copy: "Interrompue : le disque a été débranché pendant la copie. La machine en cours n’est pas sauvegardée ; son fichier incomplet sera supprimé au prochain branchement du disque.",
        disk_pulled_after_copy: "Interrompue : le disque a été débranché avant son éjection. Les dernières copies ne sont pas garanties : rebranchez-le, puis vérifiez ses copies.",
      },
      disksV2: {
        summary: {
          pulled: "Débranché pendant son utilisation. Rebranchez-le, puis vérifiez ses copies.",
        },
      },
      launch: {
        reuse: "PBO ouvre le disque si besoin, puis Proxmox y copie les machines, l’une après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
        firstUse: "PBO ouvre le disque si besoin, puis Proxmox y copie les machines, l’une après l’autre. Rien de ce qui est déjà sur le disque n’est effacé.",
        verifyHelp: "PBO lit chaque copie depuis le disque (plus long) : cela prouve qu’elle est complète et lisible.",
        warning: {
          verify_recommended: "Ce disque a été débranché sans éjection : ses dernières copies sont peut-être abîmées. Vérifiez-les depuis la page du disque.",
        },
      },
      diskSheet: {
        verify: {
          text: "Le disque a été débranché {when} pendant son utilisation. Ses dernières copies sont peut-être abîmées : vérifiez-les.",
        },
      },
      activityV2: {
        summary: {
          verifyOk: "Vérification terminée, sans erreur",
          verifyFailed: "Vérification : {reason}",
          verifyRunning: "Vérification en cours…",
          runCancelled: "Arrêtée par vous",
          backupVersions: "Sauvegarde réussie · machines copiées : {n}, {size}",
        },
      },
      direct: {
        failure: {
          disk_pulled: "le disque a été débranché",
        },
        run: {
          read: "{size} lus",
          reading: "Vérification {n} sur {total} : {guest}",
        },
        verify: {
          damagedTitle: "Sauvegardes abîmées sur ce disque : {n}",
          help: "Lit toutes les sauvegardes faites par PBO sur ce disque et les compare à leur empreinte. Une sauvegarde sans empreinte est testée, puis en reçoit une. Cela peut durer des heures ; vous pouvez l’arrêter.",
          count: "abîmées : {n}",
        },
        launch: {
          estimate: "Environ {needed} à copier, d’après la taille des dernières copies (machines : {count}) · {free} libres.",
          estimateMax: "Au plus {needed} à copier (machines : {count}) · {free} libres. Une machine jamais sauvegardée compte pour la taille totale de ses disques ; la copie est en général bien plus petite.",
        },
        foreign: "non créées par PBO : {n}",
        retention: {
          some: "Avec ce réglage, la prochaine sauvegarde réussie supprimera d’anciennes sauvegardes ({n}) : {groups}.",
        },
      },
    },
  },
  pbs: {
    en: {
      disksV2: {
        field: {
          handoff: "Handed to PBS",
        },
      },
      runModal: {
        steps: {
          sync: "Copy",
        },
        noResources: "The list of machines appears when the copy starts.",
        title: {
          verifyFailed: "The check failed",
        },
      },
      activityV2: {
        summary: {
          runCancelled: "Stopped by you, the disk was released",
        },
      },
      guards: {
        alert: {
          verify_recommended: "{name} was unplugged without ejecting: its last copy may be incomplete. Plug it in again, then check it",
        },
        badge: {
          damaged_versions: "Damaged versions: {count}",
        },
      },
      launch: {
        verifyHelp: "PBS verifies the versions copied by this backup (slower: it reads them again).",
        warning: {
          verify_recommended: "This disk was unplugged without ejecting. Tick “Check the copies”, or check it from the page of the disk.",
        },
        estimateUpper: "At most about {needed} to copy (versions: {count}) · {free} free. The contents of the disk will be known after this backup.",
        estimateNoFree: "About {needed} to copy (versions: {count}).",
      },
    },
    fr: {
      disksV2: {
        field: {
          handoff: "Confié à PBS",
        },
      },
      runModal: {
        steps: {
          sync: "Copie",
        },
        noResources: "La liste des machines apparaît au début de la copie.",
        title: {
          verifyFailed: "La vérification a échoué",
        },
      },
      activityV2: {
        summary: {
          runCancelled: "Arrêtée par vous, le disque a été libéré",
        },
      },
      guards: {
        alert: {
          verify_recommended: "{name} a été débranché sans éjection : sa dernière copie est peut-être incomplète. Rebranchez-le, puis vérifiez-la",
        },
        badge: {
          damaged_versions: "Versions abîmées : {count}",
        },
      },
      launch: {
        verifyHelp: "PBS vérifie les versions copiées par cette sauvegarde (plus long : il les lit à nouveau).",
        warning: {
          verify_recommended: "Ce disque a été débranché sans éjection. Cochez « Vérifier les copies », ou vérifiez-le depuis la page du disque.",
        },
        estimateUpper: "Au plus environ {needed} à copier (versions : {count}) · {free} libres. Le contenu du disque sera connu après cette sauvegarde.",
        estimateNoFree: "Environ {needed} à copier (versions : {count}).",
      },
    },
  },
};

/** The texts of the application, in the words of this style. */
export function consoleWords(language: Language, mode: BackupMode): TranslationDictionary {
  return withWords(withWords(dictionary(language, mode), BOTH[language]), OF_MODE[mode][language]);
}
