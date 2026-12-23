import { useEffect, useState } from 'react';

export type SessionActor = {
  authenticated: boolean;
  role: string;
  auth_enabled?: boolean;
  principal_id?: string;
  principal_kind?: string;
  actor_label?: string;
  can_read_annotations?: boolean;
  can_write_annotations?: boolean;
  [key: string]: unknown;
};

let sessionPromise: Promise<SessionActor | null> | null = null;

export function loadSessionActor(force = false): Promise<SessionActor | null> {
  if (!sessionPromise || force) {
    sessionPromise = fetch('/api/v1/session', { credentials: 'same-origin' })
      .then((response) => (response.ok ? (response.json() as Promise<SessionActor>) : null))
      .catch(() => null);
  }
  return sessionPromise;
}

export function useSessionActor(): { session: SessionActor | null; loading: boolean } {
  const [session, setSession] = useState<SessionActor | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    loadSessionActor().then((value) => {
      if (!alive) return;
      setSession(value);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, []);

  return { session, loading };
}
