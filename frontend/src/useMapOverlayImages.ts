import { useEffect, useMemo, useRef, useState } from "react";
import { overlayLayer, type MapOverlay, type MapOverlayLayer } from "./mapOverlays";

interface LoadedOverlay {
  source: string;
  // The `dataKey` (world revision) it was rendered for.
  data: string;
}

interface OverlayImages {
  // The `geometryKey` (world, projection, orientation, size) every entry was rendered for.
  geometry: string | null;
  images: Partial<Record<MapOverlay, LoadedOverlay>>;
}

const NO_IMAGES: string[] = [];

// Fetches the active map overlays (#1132) and returns their image sources, bottom first, for
// MapCanvas to composite. Each overlay is fetched once per (geometry, data) and kept while it's
// still wanted, so toggling one off and on again costs nothing.
//
// `geometryKey` names what decides where things are drawn (world, projection, orientation): when
// it changes every overlay is dropped at once, since a stale one would sit misaligned over the
// new map. `dataKey` names the world's revision: when only it changes (stepping), the previous
// revision's overlay stays up until the new one lands, so overlays don't blink on every step.
// `null` geometry (no world, a view without overlays, a recording) shows and fetches nothing.
export function useMapOverlayImages(
  geometryKey: string | null,
  dataKey: string,
  overlays: MapOverlay[],
  fetchLayer: (layer: MapOverlayLayer) => Promise<{ image_base64: string }>,
  onError: (error: unknown) => void,
): string[] {
  const [loaded, setLoaded] = useState<OverlayImages>({ geometry: null, images: {} });
  const fetchRef = useRef(fetchLayer);
  fetchRef.current = fetchLayer;
  const errorRef = useRef(onError);
  errorRef.current = onError;
  const currentRef = useRef({ geometryKey, dataKey });
  currentRef.current = { geometryKey, dataKey };
  // Requests already out, by geometry|data|overlay, so re-renders don't duplicate them.
  const inflightRef = useRef(new Set<string>());
  const overlaysKey = overlays.join(",");

  // Images for another geometry are dropped for good, not just hidden: a key that comes back (a
  // climate overlay's availability returns, say) must not show what was rendered before it left.
  useEffect(() => {
    setLoaded((cur) => (cur.geometry === geometryKey ? cur : { geometry: null, images: {} }));
  }, [geometryKey]);

  useEffect(() => {
    if (geometryKey === null) return;
    const have = loaded.geometry === geometryKey ? loaded.images : {};
    for (const overlay of overlays) {
      const request = `${geometryKey}|${dataKey}|${overlay}`;
      if (have[overlay]?.data === dataKey || inflightRef.current.has(request)) continue;
      inflightRef.current.add(request);
      fetchRef.current(overlayLayer(overlay))
        .then((resp) => {
          const current = currentRef.current;
          if (current.geometryKey !== geometryKey || current.dataKey !== dataKey) return;
          setLoaded((cur) => ({
            geometry: geometryKey,
            images: {
              ...(cur.geometry === geometryKey ? cur.images : {}),
              [overlay]: { source: `data:image/png;base64,${resp.image_base64}`, data: dataKey },
            },
          }));
        })
        .catch((err) => {
          if (currentRef.current.geometryKey === geometryKey) errorRef.current(err);
        })
        .finally(() => inflightRef.current.delete(request));
    }
    // `loaded` is read, not a trigger: a landed image needs no new requests.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [geometryKey, dataKey, overlaysKey]);

  return useMemo(() => {
    if (geometryKey === null || loaded.geometry !== geometryKey) return NO_IMAGES;
    const sources = overlays.flatMap((overlay) => loaded.images[overlay]?.source ?? []);
    return sources.length > 0 ? sources : NO_IMAGES;
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [geometryKey, loaded, overlaysKey]);
}
