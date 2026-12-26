// "phrase": the resources are the shared page, as it is.
import "./phrase.css";
import { ResourcesView } from "../../views/resources/ResourcesView";
import type { StyleModule } from "../types";
import { PhraseDashboard } from "./PhraseDashboard";
import { PhraseShell } from "./PhraseShell";

const phrase: StyleModule = { Shell: PhraseShell, Dashboard: PhraseDashboard, Resources: ResourcesView };
export default phrase;
