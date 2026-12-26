// "classic": the interface of PBO before version 1.0. Its dashboard and its
// resources table are the views the other styles take their shared parts from.
import "./classic.css";

import { DashboardView } from "../../views/dashboard/DashboardView";
import { ResourcesView } from "../../views/resources/ResourcesView";
import type { StyleModule } from "../types";
import { ClassicShell } from "./ClassicShell";

const classic: StyleModule = { Shell: ClassicShell, Dashboard: DashboardView, Resources: ResourcesView };
export default classic;
