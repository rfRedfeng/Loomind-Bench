import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, HashRouter } from "react-router-dom";
import App from "./App";
import {restoreAppearance} from "./appearance/runtime";
import { isStatic } from "./page-system/transport";
import "./index.css";
import "./components/workspace.css";
import "./page-system/styles/panel.css";
import "./page-system/styles/records.css";
import "./page-system/styles/charts.css";
import "./r5/r5.css";

// Instance page components are plain scripts loaded at runtime — no bundler on
// their side — so React is handed to them through the global scope.
/* eslint-disable @typescript-eslint/no-explicit-any */
(window as any).React = React;
(window as any).ReactDOM = ReactDOM;
/* eslint-enable @typescript-eslint/no-explicit-any */

// Older versions cached an AI token in the browser settings.
try {
  localStorage.removeItem("loomind_write_token");
} catch {
  // A disabled storage backend does not affect cookie authentication.
}
restoreAppearance();

const Router = isStatic ? HashRouter : BrowserRouter;

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Router>
      <App />
    </Router>
  </React.StrictMode>
);
