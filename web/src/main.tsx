import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, HashRouter } from "react-router-dom";
import App from "./App";
import { applyCustomColors, getCustomColors, restoreBackground } from "./theme";
import { isStatic } from "./page-system/transport";
import "./index.css";

// Instance page components are plain scripts loaded at runtime — no bundler on
// their side — so React is handed to them through the global scope.
/* eslint-disable @typescript-eslint/no-explicit-any */
(window as any).React = React;
(window as any).ReactDOM = ReactDOM;
/* eslint-enable @typescript-eslint/no-explicit-any */

try { applyCustomColors(getCustomColors(),false); restoreBackground(); } catch { /* Invalid saved colors keep the built-in theme. */ }

const Router = isStatic ? HashRouter : BrowserRouter;

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Router>
      <App />
    </Router>
  </React.StrictMode>
);
