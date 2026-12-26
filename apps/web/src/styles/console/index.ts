import "./console.css";
import type { StyleModule } from "../types";
import { ConsoleDashboard } from "./ConsoleDashboard";
import { ConsoleDisk } from "./ConsoleDisk";
import { ConsoleDisks } from "./ConsoleDisks";
import { ConsoleMachine } from "./ConsoleMachine";
import { ConsoleMachines } from "./ConsoleMachines";
import { ConsoleRun } from "./ConsoleRun";
import { ConsoleShell } from "./ConsoleShell";
import { consoleWords } from "./words";

const style: StyleModule = {
  Shell: ConsoleShell,
  Dashboard: ConsoleDashboard,
  Resources: ConsoleMachines,
  pages: { Machine: ConsoleMachine, Disks: ConsoleDisks, Disk: ConsoleDisk, Run: ConsoleRun },
  words: consoleWords,
};
export default style;
