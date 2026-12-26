import { lazy, Suspense, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";

import { AuthProvider, useAuth } from "./AuthContext";
import { BackupModeProvider } from "./backupMode";
import { LoginPage } from "./pages/LoginPage";
import { SETUP_PATH, reconfigureStep, setupRedirect } from "./setup/logic";
import { StyleProvider, useUiStyle } from "./styles/StyleProvider";
import { AppShellV2 } from "./shell/AppShellV2";
import { ConnectionToast } from "./shell/ConnectionToast";
import { NoticeToasts } from "./shell/NoticeToasts";
import { DisksView } from "./views/disks/DisksView";
import { DiskSheetView } from "./views/disks/DiskSheetView";
import { DirectDialogs } from "./views/disks/DirectDialogs";
import { LaunchBackupDialog, type LaunchChoice } from "./views/disks/LaunchBackupDialog";
import { ActivityView } from "./views/activity/ActivityView";
import { PlanningView } from "./views/planning/PlanningView";
import { IntegrationsView } from "./views/integrations/IntegrationsView";
import { NotificationsView } from "./views/notifications/NotificationsView";
import { SettingsView } from "./views/settings/SettingsView";
import { UpdateProvider } from "./views/updates/UpdateProvider";
import { UpdateScreen } from "./views/updates/UpdateScreen";
import { CommandsProvider } from "./views/commands";
import { RestoreDialog } from "./views/restore/RestoreDialog";
import type { RestoreTarget } from "./views/restore/restoreModel";
import { CommandPalette } from "./shell/CommandPalette";
import { ProxmoxJobsSection } from "./views/resources/ProxmoxJobsSection";
import { expectRunModal, openRunModal } from "./runs/openRun";
import { ConfirmModal } from "./components/ConfirmModal";
import { ErrorBanner } from "./components/ErrorBanner";
import { LoadingBlock } from "./components/LoadingBlock";
import { useAppData } from "./hooks/useAppData";
import { translations, type Language } from "./i18n";
import { dictionary } from "./i18nDirect";
import { errorText } from "./notices";
import type { ExternalDisk } from "./types";
import { useOnline } from "./useConnection";

interface ConfirmState {
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel: string;
  tone: "danger" | "warning" | "info";
  onConfirm: () => void;
  extra?: ReactNode;
}

/** Direct mode: no source datastore. The API requires a value, the UI shows none. */
const DIRECT_SOURCE = "direct";

// Inner app — rendered only when authenticated
function AuthenticatedApp() {
  // Language: English by default, per account + localStorage (AuthContext).
  const { language, setLanguage } = useAuth();
  const { module: styleModule } = useUiStyle();
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);

  const {
    data,
    loading,
    error,
    notices,
    isSaving,
    proxmoxSyncing,
    pbsSyncing,
    load,
    refresh,
    dismissNotice,
    mutateAssetIgnore,
    mutateBackupJobSelection,
    runProxmoxSync,
    runPBSSync,
    startExternalBackup,
    ejectDisk,
    cleanupActivityRuns,
  } = useAppData();

  // Phase 8.3: "direct" = the disk stays on the Proxmox host.
  const mode = data?.systemVersion?.backup_mode ?? "pbs";
  const t = dictionary(language, mode);
  // Phase 6c: the source datastore was deleted on PBS (last datastore check).
  const missingDatastore =
    data?.datastoreHealth?.checked && data.datastoreHealth.source?.state === "missing" ? data.datastoreHealth.source.name : null;
  const runsKey = data
    ? [
        ...data.externalBackupRuns.map((run) => `${run.id}:${run.status}`),
        ...data.scheduledBackupRuns.map((run) => `p${run.id}:${run.status}`),
        `e${data.scheduledBackupEvents.length}`,
      ].join(",")
    : "";

  function handleLanguageChange(nextLanguage: Language) {
    setLanguage(nextLanguage);
  }


  function openConfirm(nextState: ConfirmState) { setConfirmState(nextState); }
  function closeConfirm() { setConfirmState(null); }

  // Phase 5f: the launch dialog (estimate, warnings, SMART confirmation, options).
  const [launchDisk, setLaunchDisk] = useState<ExternalDisk | null>(null);

  // Phase 8.3: preparation or new recovery key of a disk kept on the Proxmox host.
  const [directDialog, setDirectDialog] = useState<{ request: "prepare" | "recoveryKey"; diskId: number } | null>(null);

  // Phase 8.5: put a VM or a container back in Proxmox.
  const [restoreTarget, setRestoreTarget] = useState<RestoreTarget | null>(null);

  function handleExternalBackupRequest(disk: ExternalDisk) {
    if (!disk.trusted) {
      openConfirm({
        title: t.confirmExternalBackupTitle,
        description: t.externalBackupBlockedUntrusted,
        confirmLabel: t.dismiss, cancelLabel: t.cancel, tone: "warning",
        onConfirm: closeConfirm,
      });
      return;
    }
    setLaunchDisk(disk);
  }

  function startLaunch(disk: ExternalDisk, choice: LaunchChoice) {
    setLaunchDisk(null);
    // Long action: follow it in the live run modal.
    void startExternalBackup(disk.id, t.externalBackupSummary, choice.autoEject, {
      verifyAfterBackup: choice.verifyAfterBackup,
      smartOverride: choice.smartOverride,
    }).then((run) => {
      if (run) openRunModal(run.id);
    });
  }

  function handleDiskEjectRequest(disk: ExternalDisk) {
    openConfirm({
      title: t.ejectDiskTitle,
      description: mode === "direct" ? `${disk.display_name}. ${t.direct.ejectConfirm}` : [`${t.diskName}: ${disk.display_name}`, t.ejectDiskConfirmation].join(" "),
      confirmLabel: t.ejectDiskAction,
      cancelLabel: t.cancel,
      tone: "warning",
      onConfirm: () => {
        closeConfirm();
        expectRunModal(); // the eject run id arrives over SSE
        void ejectDisk(disk.id, t.ejectDiskSuccess);
      },
    });
  }

  if (loading || !styleModule) {
    return (
      <div className="centered-shell">
        <LoadingBlock label={t.loading} />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="centered-shell">
        <section className="panel-card panel-narrow">
          <h1 className="page-title">{t.error}</h1>
          {error ? <ErrorBanner dismissLabel={t.dismiss} message={errorText(error, t)} /> : null}
          <button className="action-button" onClick={() => void load()} type="button">
            {t.retry}
          </button>
        </section>
      </div>
    );
  }

  // The style in use arranges these two pages its own way.
  const { Dashboard, Resources } = styleModule;
  const machineActions = { jobs: data.proxmoxBackupJobs, onIgnore: mutateAssetIgnore, onJobSelection: mutateBackupJobSelection };
  return (
    <BackupModeProvider value={mode}>
      <UpdateProvider>
      {/* Around the shell: the run window (in the shell) starts commands too. */}
      <CommandsProvider value={{ backup: handleExternalBackupRequest, eject: handleDiskEjectRequest, direct: (request, disk) => setDirectDialog({ request, diskId: disk.id }), restore: setRestoreTarget, refresh }}>
      <AppShellV2 language={language} onLanguageChange={handleLanguageChange} t={t} disks={data.disks} vms={data.vms} status={{
        proxmoxConnected: data.proxmoxStatus.connected,
        agentConnected: data.agentStatus.status === "connected",
        pbsConnected: mode === "direct" ? undefined : data.pbsStatus.connected,
        events: data.scheduledBackupEvents,
        runs: data.externalBackupRuns,
      }}>
        {/* B26: no global banner, every notice is a toast. */}
        <ConnectionToast t={t} />
        <UpdateScreen t={t} />
        <NoticeToasts notices={notices} onShown={dismissNotice} t={t} />

        {/* B55: ⌘K, inside the commands (back up / eject a disk from the palette). */}
        <CommandPalette t={t} language={language} onLanguageChange={handleLanguageChange} disks={data.disks} vms={data.vms} runs={data.externalBackupRuns} />
        <Routes>
          <Route
            element={
              <Dashboard
                overview={data.overview}
                disks={data.disks}
                vms={data.vms}
                runs={data.externalBackupRuns}
                events={data.scheduledBackupEvents}
                scheduledRuns={data.scheduledBackupRuns}
                agentStatus={data.agentStatus}
                agentConfigured={data.agentStatus.last_heartbeat_at !== null}
                pveConnected={data.proxmoxStatus.connected}
                pbsConnected={data.pbsStatus.connected}
                language={language}
                t={t}
                onChanged={refresh}
                missingDatastore={missingDatastore}
                alerts={data.diskAlerts}
                machineActions={machineActions}
              />
            }
            path="/"
          />
          <Route
            element={
              <>
                <Resources
                  vms={data.vms}
                  language={language}
                  t={t}
                  {...machineActions}
                />
                <div className="mt-8">
                  <ProxmoxJobsSection jobs={data.proxmoxBackupJobs} vms={data.vms} language={language} t={t} onChanged={refresh} />
                </div>
              </>
            }
            path="/assets"
          />
          <Route
            element={
              <DisksView
                disks={data.disks}
                runs={data.externalBackupRuns}
                language={language}
                t={t}
                onBackup={(disk) => handleExternalBackupRequest(disk)}
                alerts={data.diskAlerts}
                onEject={handleDiskEjectRequest}
                isStarting={(diskId) => isSaving(`external-backup-${diskId}`)}
                isEjecting={(diskId) => isSaving(`disk-eject-${diskId}`)}
                onChanged={refresh}
                datastoreHealth={data.datastoreHealth}
              />
            }
            path="/disks"
          />
          <Route
            element={<DiskSheetView disks={data.disks} runs={data.externalBackupRuns} alerts={data.diskAlerts} events={data.scheduledBackupEvents} language={language} t={t} onChanged={refresh} />}
            path="/disks/:id"
          />
          <Route
            element={
              <PlanningView
                events={data.scheduledBackupEvents}
                disks={data.disks}
                vms={data.vms}
                defaultDatastore={mode === "direct" ? DIRECT_SOURCE : (data.pbsStatus.datastore ?? "")}
                language={language}
                t={t}
                refreshKey={runsKey}
                onChanged={refresh}
              />
            }
            path="/planning"
          />
          <Route
            element={
              <IntegrationsView
                language={language}
                t={t}
                onSync={(key) => (key === "pve" ? runProxmoxSync(t.proxmoxSyncSummary) : runPBSSync(t.pbsSyncSummary))}
                syncing={(key) => (key === "pve" ? proxmoxSyncing : pbsSyncing)}
                missingDatastore={missingDatastore}
                onDatastoreChanged={refresh}
              />
            }
            path="/integrations"
          />
          <Route
            element={
              <ActivityView
                language={language}
                t={t}
                refreshKey={runsKey}
                cleaning={isSaving("activity-cleanup")}
                onCleanup={() => cleanupActivityRuns(10, t.activityCleanupSummary)}
              />
            }
            path="/activity"
          />
          <Route element={<NotificationsView language={language} t={t} />} path="/notifications" />
          <Route element={<SettingsView language={language} t={t} />} path="/settings" />
        </Routes>

      <LaunchBackupDialog disk={launchDisk} onClose={() => setLaunchDisk(null)} onStart={startLaunch} language={language} t={t} />
      <DirectDialogs
        request={directDialog?.request ?? null}
        disk={data.disks.find((disk) => disk.id === directDialog?.diskId)}
        onClose={() => setDirectDialog(null)}
        onChanged={refresh}
        language={language}
        t={t}
      />
      <RestoreDialog target={restoreTarget} disks={data.disks} onClose={() => setRestoreTarget(null)} onStarted={refresh} language={language} t={t} />
      <ConfirmModal
        cancelLabel={confirmState?.cancelLabel ?? t.cancel}
        confirmLabel={confirmState?.confirmLabel ?? t.confirm}
        description={confirmState?.description ?? ""}
        extra={confirmState?.extra}
        onCancel={closeConfirm}
        onConfirm={() => confirmState?.onConfirm()}
        open={confirmState !== null}
        title={confirmState?.title ?? ""}
        tone={confirmState?.tone ?? "warning"}
      />
      </AppShellV2>
      </CommandsProvider>
      </UpdateProvider>
    </BackupModeProvider>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <StyleProvider>
        <AppInner />
      </StyleProvider>
    </AuthProvider>
  );
}

// The wizard (Tailwind + shadcn/ui, Geist) is its own chunk: the other pages
// never load its CSS or fonts unless the setup is running.
const SetupWizard = lazy(() => import("./setup/SetupWizard").then((module) => ({ default: module.SetupWizard })));

function AppInner() {
  const { status, setupCompleted, markSetupCompleted, language } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  // We need t for LoginPage — use default language here
  const t = translations[language];
  const online = useOnline();
  const { module: styleModule } = useUiStyle();

  const loading = (
    <div className="centered-shell">
      <LoadingBlock label={online ? t.loading : t.apiErrors.network} />
    </div>
  );
  const wizard = (
    <Suspense fallback={loading}>
      <SetupWizard
        onFinished={(path) => {
          markSetupCompleted();
          navigate(path ?? "/", { replace: true });
        }}
      />
    </Suspense>
  );

  if (status === "loading" || !styleModule) {
    return loading;
  }
  if (status === "needs-setup") {
    return location.pathname === SETUP_PATH ? wizard : <Navigate to={SETUP_PATH} replace />;
  }
  if (status !== "authenticated") {
    return <LoginPage t={t} />;
  }
  const reconfigure = setupCompleted ? reconfigureStep(location.pathname) : null;
  if (reconfigure) {
    return (
      <Suspense fallback={loading}>
        <SetupWizard reconfigure={reconfigure} onFinished={(path) => navigate(path ?? "/integrations", { replace: true })} />
      </Suspense>
    );
  }
  const redirect = setupRedirect(location.pathname, setupCompleted);
  if (redirect) {
    return <Navigate to={redirect} replace />;
  }
  if (setupCompleted === false) {
    return wizard;
  }

  return <AuthenticatedApp />;
}
