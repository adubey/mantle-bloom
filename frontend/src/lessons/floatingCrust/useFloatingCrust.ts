import { useEffect, useState } from "react";
import { API_BASE } from "../../api";
import type { Coast } from "./floatingCrustModel";

// The five small sections arrive together. Moving the slider never waits on the network.
export async function fetchCoast(signal: AbortSignal): Promise<Coast> {
  const response = await fetch(`${API_BASE}/public/lessons/floating-crust`, { signal });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export function useFloatingCrust(load: typeof fetchCoast) {
  const [coast, setCoast] = useState<Coast | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load(signal).then(
      (data) => { if (!signal.aborted) setCoast(data); },
      () => { if (!signal.aborted) setFailed(true); },
    );
    return () => controller.abort();
  }, [load, attempt]);

  return { coast, failed, retry: () => { setFailed(false); setAttempt((n) => n + 1); } };
}
