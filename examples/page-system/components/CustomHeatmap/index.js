"use strict";
(() => {
  // ../../../../../tmp/loomind-component-jrs5nkuu/react.js
  var React = window.React;
  var react_default = React;
  var useState = React.useState;
  var useEffect = React.useEffect;
  var useMemo = React.useMemo;
  var useCallback = React.useCallback;
  var useRef = React.useRef;
  var useReducer = React.useReducer;
  var useContext = React.useContext;
  var useLayoutEffect = React.useLayoutEffect;
  var createElement = React.createElement;
  var Fragment = React.Fragment;
  var Component = React.Component;
  var createContext = React.createContext;
  var memo = React.memo;
  var forwardRef = React.forwardRef;
  var useId = React.useId;
  var useSyncExternalStore = React.useSyncExternalStore;

  // examples/page-system/components/CustomHeatmap/index.tsx
  function CustomHeatmap({ data }) {
    const days = data;
    if (!days.length) return /* @__PURE__ */ react_default.createElement("p", null, "\u6682\u65E0\u8BAD\u7EC3\u6D3B\u52A8\u3002");
    return /* @__PURE__ */ react_default.createElement("div", { className: "grid grid-cols-7 gap-2" }, days.map((day) => /* @__PURE__ */ react_default.createElement("div", { key: day.date, title: `${day.date} \xB7 ${day.count} \u6B21\u8BAD\u7EC3`, className: `flex aspect-square items-center justify-center rounded border border-line text-xs tabular-nums ${day.count > 0 ? "bg-accent/20 text-accent" : "bg-panel2 text-dim"}` }, day.date.slice(-2))));
  }

  // ../../../../../tmp/loomind-component-jrs5nkuu/entry.tsx
  window.__LOOMIND_COMPONENTS__ = window.__LOOMIND_COMPONENTS__ || {};
  window.__LOOMIND_COMPONENTS__["CustomHeatmap"] = CustomHeatmap;
})();
