import { useEffect, useState } from "react";

/** Server-side settings the UI depends on (GET /api/config/). */
export interface AppConfig {
  demoMode: boolean;
  sourceUrl: string;
  annotationCap: number | null;
  uploadsDisabledMessage: string | null;
}

const FALLBACK: AppConfig = {
  demoMode: false,
  sourceUrl: "",
  annotationCap: null,
  uploadsDisabledMessage: null,
};

let pending: Promise<AppConfig> | null = null;

/** Fetched once per page load and shared. In demo mode this request is also
 *  what issues the visitor's `wsi_sid` cookie. */
export function loadConfig(): Promise<AppConfig> {
  pending ??= fetch("/api/config/")
    .then((r) => (r.ok ? (r.json() as Promise<AppConfig>) : FALLBACK))
    .catch(() => FALLBACK);
  return pending;
}

/** `null` until loaded — callers should render nothing demo-dependent yet,
 *  so the upload zone never flashes up on the public demo. */
export function useAppConfig(): AppConfig | null {
  const [cfg, setCfg] = useState<AppConfig | null>(null);
  useEffect(() => {
    let live = true;
    loadConfig().then((c) => live && setCfg(c));
    return () => {
      live = false;
    };
  }, []);
  return cfg;
}
