import { Routes, Route, Navigate } from "react-router-dom";
import { useEffect, useState } from "react";
import Overview from "./pages/Overview";
import Projects from "./pages/Projects";
import Ideas from "./pages/Ideas";
import Calendar from "./pages/Calendar";
import Activity from "./pages/Activity";
import Usage from "./pages/Usage";
import Connections from "./pages/Connections";
import Settings from "./pages/Settings";
import CustomPage from "./pages/CustomPage";
import { api } from "./api";

type CustomRoute = { id: string; label: string; route: string };

export default function App() {
  const [custom, setCustom] = useState<CustomRoute[]>([]);
  // Custom routes come from site.json. Rendering <Routes> before they arrive
  // would let "*" swallow a custom URL and bounce the user home, so hold the
  // tree until the first fetch settles.
  const [routesReady, setRoutesReady] = useState(false);

  useEffect(() => {
    api.pages()
      .then((r) => setCustom(r.pages || []))
      .catch(() => setCustom([]))
      .finally(() => setRoutesReady(true));
  }, []);

  if (!routesReady) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-faint">
        载入中…
      </div>
    );
  }

  return (
    <Routes>
      <Route path="/"                 element={<Overview />} />
      <Route path="/projects"         element={<Projects />} />
      <Route path="/projects/:slug"   element={<Projects />} />
      <Route path="/ideas"            element={<Ideas />} />
      <Route path="/calendar"         element={<Calendar />} />
      <Route path="/activity"         element={<Activity />} />
      <Route path="/usage"            element={<Usage />} />
      <Route path="/connections"      element={<Connections />} />
      <Route path="/settings"         element={<Settings />} />

      {custom.map((cp) => (
        <Route key={cp.id} path={cp.route} element={<CustomPage id={cp.id} />} />
      ))}

      <Route path="/p/:id" element={<CustomPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
