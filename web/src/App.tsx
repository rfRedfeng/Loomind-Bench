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

export const NAV = [
  { id: "overview",    label: "总览",  to: "/" },
  { id: "projects",    label: "项目",  to: "/projects" },
  { id: "ideas",       label: "想法",  to: "/ideas" },
  { id: "calendar",    label: "日程",  to: "/calendar" },
  { id: "activity",    label: "动态",  to: "/activity" },
  { id: "usage",       label: "用量",  to: "/usage" },
];

export const NAV_LOW = [
  { id: "connections", label: "数据连接", to: "/connections" },
  { id: "settings",    label: "设置",     to: "/settings" },
];

export default function App() {
  return (
    <Routes>
      <Route path="/"            element={<Overview />} />
      <Route path="/projects"    element={<Projects />} />
      <Route path="/projects/:slug" element={<Projects />} />
      <Route path="/ideas"       element={<Ideas />} />
      <Route path="/calendar"    element={<Calendar />} />
      <Route path="/activity"    element={<Activity />} />
      <Route path="/usage"       element={<Usage />} />
      <Route path="/connections" element={<Connections />} />
      <Route path="/settings"    element={<Settings />} />
      {/* Instance-private pages are served by id; unknown ids fall through. */}
      <Route path="/p/:id"       element={<CustomPage />} />
      <Route path="*"            element={<Navigate to="/" replace />} />
    </Routes>
  );
}
