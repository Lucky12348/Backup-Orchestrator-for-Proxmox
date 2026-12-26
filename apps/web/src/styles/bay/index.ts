import "./bay.css";
import { BayDashboard } from "./BayDashboard";
import { BayResources } from "./BayResources";
import { BayShell } from "./BayShell";
import type { StyleModule } from "../types";

const bay: StyleModule = { Shell: BayShell, Dashboard: BayDashboard, Resources: BayResources };
export default bay;
