export type NavItem = { id: string; label: string; to: string };

export const NAV: NavItem[] = [
  { id: "overview", label: "总览", to: "/" },
  { id: "projects", label: "项目", to: "/projects" },
  { id: "ideas",    label: "想法", to: "/ideas" },
  { id: "calendar", label: "日程", to: "/calendar" },
  { id: "activity", label: "动态", to: "/activity" },
  { id: "usage",    label: "用量", to: "/usage" },
];

export const NAV_LOW: NavItem[] = [
  { id: "connections", label: "数据连接", to: "/connections" },
  { id: "settings",    label: "设置",     to: "/settings" },
];
