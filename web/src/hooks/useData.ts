import { api } from "../api";
import { useApi, usePoll } from "./useApi";

// One hook per resource. Pages import these, never `api` directly, so a
// change to the wire format touches exactly one file.

export const useStatus   = () => useApi(() => api.status(), []);
export const useProjects = () => useApi(() => api.projects(), []);
export const useProject  = (slug?: string) =>
  useApi(() => (slug ? api.project(slug) : Promise.resolve({})), [slug]);
export const useIdeas    = () => useApi(() => api.ideas(), []);
export const useCalendar = () => useApi(() => api.calendar(), []);
export const useUsage    = () => useApi(() => api.usage(), []);
export const useTimeline = (days = 14) => useApi(() => api.timeline(days), [days]);
export const useCustomPage = (id?: string) =>
  useApi(() => (id ? api.customPage(id) : Promise.resolve(null)), [id]);

export const useConnections = () => usePoll(() => api.connections(), 60_000);
