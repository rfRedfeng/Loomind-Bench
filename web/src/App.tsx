import { Routes, Route, Navigate } from "react-router-dom";
import Overview from "./pages/Overview";
import Projects from "./pages/Projects";
import Ideas from "./pages/Ideas";
import Calendar from "./pages/Calendar";
import Activity from "./pages/Activity";
import Usage from "./pages/Usage";
import Connections from "./pages/Connections";
import Settings from "./pages/Settings";
import CustomPage from "./pages/CustomPage";

export default function App() {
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
      <Route path="/p/:id"            element={<CustomPage />} />
      <Route path="*"                 element={<Navigate to="/" replace />} />
    </Routes>
  );
}
