import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./index.css";

// Instance page components are plain scripts loaded at runtime — no bundler on
// their side — so React is handed to them through the global scope.
/* eslint-disable @typescript-eslint/no-explicit-any */
(window as any).React = React;
(window as any).ReactDOM = ReactDOM;
/* eslint-enable @typescript-eslint/no-explicit-any */

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>
);
