import "./matrix.css";
import { MatrixDashboard } from "./MatrixDashboard";
import { MatrixResources } from "./MatrixResources";
import { MatrixShell } from "./MatrixShell";
import type { StyleModule } from "../types";

const matrix: StyleModule = { Shell: MatrixShell, Dashboard: MatrixDashboard, Resources: MatrixResources };
export default matrix;
