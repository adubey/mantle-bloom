// The planet's picture with a button on each place (#1219). The buttons' positions come from the same build as the
// picture, so they cannot drift apart.

import { useEffect, useState, type ReactNode } from "react";
import { t } from "../i18n";
import { KIND_NAME } from "./answers";
import type { Site, SiteKind } from "./meltingModel";

export interface PlaceMapProps {
  file: string;
  width: number;
  height: number;
  sites: Site[];
  selected: string | null;
  onSelect: (id: string) => void;
  onReload: () => void;
}

export function PlaceMap({ file, width, height, sites, selected, onSelect, onReload }: PlaceMapProps) {
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [file]);
  const counts: Partial<Record<SiteKind, number>> = {};
  const dots: ReactNode[] = [];
  const buttons = sites.map((site) => {
    const n = (counts[site.kind] = (counts[site.kind] ?? 0) + 1);
    const label = n === 1 ? t(KIND_NAME[site.kind]) : t("melting.map.numbered", { kind: t(KIND_NAME[site.kind]), n });
    // On a narrow screen the buttons sit under the map and this short mark ties each one to its dot.
    const mark = `${t(KIND_NAME[site.kind]).charAt(0)}${n}`;
    dots.push(<span key={site.id} className="melting-dot" aria-hidden="true" data-mark={mark} data-pressed={selected === site.id || undefined}
      style={{ left: `${site.button.x_pct}%`, top: `${site.button.y_pct}%` }} />);
    return (
      <button key={site.id} type="button" className="melting-place" data-mark={mark} aria-pressed={selected === site.id}
        style={broken ? undefined : { left: `${site.button.x_pct}%`, top: `${site.button.y_pct}%` }}
        onClick={() => onSelect(site.id)}>
        {label}
      </button>
    );
  });
  if (broken) {
    return (
      <div>
        <p className="lesson-note" role="alert">
          {t("melting.map.failed")}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={() => { setBroken(false); onReload(); }}>{t("common.tryAgain")}</button>
        </p>
        <div className="melting-placelist">{buttons}</div>
      </div>
    );
  }
  return (
    <div className="melting-map">
      <div className="melting-picture">
        <img className="lesson-map" src={`/melting-lesson/${file}`} width={width} height={height}
          alt={t("melting.map.alt")} onError={() => setBroken(true)} />
        {dots}
      </div>
      {buttons}
    </div>
  );
}
