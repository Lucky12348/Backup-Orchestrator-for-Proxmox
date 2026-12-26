import type { ConsoleText } from "./text";
import type { MachineState } from "./consoleModel";
import { fill } from "../../views/format";

export function machineStateText(state: MachineState, text: ConsoleText): string {
  return fill(text.state[state.reason], { days: state.days ?? 0 });
}
