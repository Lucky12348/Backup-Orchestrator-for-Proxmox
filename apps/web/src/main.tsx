import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./styles.css";
// New UI layer (Tailwind): scoped to .pbo-ui, see src/ui/ui.css. The fonts and
// colours come with the interface style in use (src/styles).
import "./ui/ui.css";
import { prepareStyle } from "./styles/StyleProvider";

prepareStyle();

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
