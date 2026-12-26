import { useEffect, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { useBackupMode } from "../backupMode";
import type { Language, TranslationDictionary } from "../i18n";
import { diskPageUrl, toastForDiskEvent } from "../liveDisks";
import { LiveRunModal } from "../runs/LiveRunModal";
import { RunMonitorProvider } from "../runs/RunMonitor";
import { useUiStyle } from "../styles/StyleProvider";
import type { MachineActions, ShellStatus } from "../styles/types";
import type { ExternalDisk, VirtualMachine } from "../types";
import { ConfirmProvider } from "../ui/confirm";
import { PortalContainerContext } from "../ui/portal";
import { homeRedirect } from "../ui/appearance";
import { AppearanceProvider, useAppearance } from "../ui/AppearanceProvider";
import { nextThemePreference } from "../setup/logic";
import { ToastProvider, useToast } from "../ui/toast";
import { DiskAvatar } from "../views/disks/DiskBits";
import { DiskDirectoryProvider } from "../views/disks/DiskTag";
import { useEvents } from "../useEvents";
import { newDiskCount } from "./shellModel";
import { recordAlertToast } from "./Inbox";

interface AppShellV2Props {
  children: ReactNode;
  language: Language;
  onLanguageChange: (language: Language) => void;
  t: TranslationDictionary;
  disks: ExternalDisk[];
  vms: VirtualMachine[];
  status: ShellStatus;
  actions: MachineActions;
}

/** What every style shares around the pages: preferences, toasts, dialogs, the
 *  run window. The menu, bars and areas are the style's own shell. */
export function AppShellV2(props: AppShellV2Props) {
  return (
    <AppearanceProvider>
      <ShellRoot {...props} />
    </AppearanceProvider>
  );
}

const HOME_REDIRECT_KEY = "pbo:home-redirected";

function ShellRoot({ children, language, onLanguageChange, t, disks, vms, status, actions }: AppShellV2Props) {
  // Phase 5j: theme, accent, density, sidebar, motion = the account's settings.
  const { prefs, attributes, loaded, update } = useAppearance();
  const { style, module } = useUiStyle();
  const preference = prefs.theme;
  const setPreference = (theme: typeof preference) => void update({ theme });
  const cycle = () => setPreference(nextThemePreference(preference));
  const location = useLocation();
  const navigate = useNavigate();
  useEffect(() => {
    if (!loaded) return;
    let done = false;
    try {
      done = window.sessionStorage.getItem(HOME_REDIRECT_KEY) === "1";
      window.sessionStorage.setItem(HOME_REDIRECT_KEY, "1");
    } catch {
      /* private mode */
    }
    const target = homeRedirect(location.pathname, prefs, done);
    if (target) navigate(target, { replace: true });
    // Only on the first page of the session, once the settings are known.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);
  const [portal, setPortal] = useState<HTMLElement | null>(null);
  const diskNames = Object.fromEntries(disks.map((disk) => [disk.id, disk.display_name]));
  const groupNames = Object.fromEntries(
    vms.filter((vm) => vm.external_id).map((vm) => [`${vm.vm_type === "ct" ? "ct" : "vm"}/${vm.external_id}`, vm.name]),
  );

  if (!module) return null; // App waits for it: never here
  const { Shell } = module;
  return (
    <div className="pbo-ui min-h-screen" {...attributes} data-style={style}>
      <PortalContainerContext.Provider value={portal}>
        <DiskDirectoryProvider disks={disks}>
        <ToastProvider
          closeLabel={t.shell.close}
          viewLabel={t.shell.view}
          renderDisk={(diskId) => {
            const disk = disks.find((item) => item.id === diskId);
            return disk ? <DiskAvatar disk={disk} t={t} size="sm" /> : null;
          }}
          onAlert={recordAlertToast}
        >
          <ConfirmProvider defaultCancelLabel={t.confirmDialogs.cancel}>
            <RunMonitorProvider diskNames={diskNames} groupNames={groupNames}>
              <Shell
                t={t}
                language={language}
                onLanguageChange={onLanguageChange}
                themePreference={preference}
                onThemeCycle={cycle}
                onThemeChange={setPreference}
                newDisks={newDiskCount(disks)}
                collapsed={prefs.sidebarCollapsed}
                disks={disks}
                vms={vms}
                status={status}
                actions={actions}
              >
                {children}
              </Shell>
              <DiskEventToasts language={language} />
              {module.pages ? null : <LiveRunModal t={t} language={language} />}
            </RunMonitorProvider>
          </ConfirmProvider>
        </ToastProvider>
        </DiskDirectoryProvider>
      </PortalContainerContext.Provider>
      {/* Radix portals land here: inside .pbo-ui, so tokens and utilities apply. */}
      <div ref={setPortal} />
    </div>
  );
}

/** Live disk events → global toasts ("New disk detected … — Review"). */
function DiskEventToasts({ language }: { language: Language }) {
  const { toast } = useToast();
  const direct = useBackupMode() === "direct";
  useEvents(["disk.added", "disk.removed"], (event) => {
    const item = toastForDiskEvent(event, language === "fr" ? "fr" : "en", direct);
    if (!item) return;
    toast({
      id: `disk-${item.key}`,
      tone: item.tone === "warning" ? "warning" : item.tone === "neutral" ? "neutral" : "info",
      title: item.message,
      diskId: (event.data as { id?: number }).id,
      action: item.action ? { label: item.action.label, href: diskPageUrl(item.action.diskId) } : undefined,
      inbox: item.inbox,
    });
  });
  return null;
}
