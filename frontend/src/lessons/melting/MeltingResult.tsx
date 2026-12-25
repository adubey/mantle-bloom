// What the student found (#1219): their marker beside the model, and their answers beside the textbook. Not scored.

import { formatNumber, t } from "../i18n";
import { GUESS_ANSWER, GUESS_OPTIONS, type Guess } from "./answers";

export interface Checked {
  distanceKm: number;
  depthKm: number;
}

export function MeltingResult({ marker, targetKm, targetDepthKm, guess, revision, date }: {
  marker: Checked | null; targetKm: number; targetDepthKm: number; guess: Guess | null; revision: string; date: string;
}) {
  const answer = t(GUESS_OPTIONS.find((o) => o.id === GUESS_ANSWER)!.label);
  return (
    <>
      <h3>{t("melting.result.fromModel")}</h3>
      {marker && (
        <p>{t("melting.result.marker", {
          distance: formatNumber(marker.distanceKm), depth: formatNumber(marker.depthKm),
          target: formatNumber(targetDepthKm), reach: formatNumber(targetKm),
        })}</p>
      )}
      <p className="lesson-note">{t("melting.result.provenance", { revision: revision.slice(0, 8), date })}</p>
      <h3>{t("melting.result.fromTextbook")}</h3>
      <p>{t(guess === GUESS_ANSWER ? "melting.result.predictionMatches" : "melting.result.predictionDiffers", { answer })}</p>
    </>
  );
}

export function ResultNotes() {
  return (
    <>
      <p className="lesson-note">{t("melting.result.cascadia")}</p>
      <p className="lesson-note">{t("melting.result.keepInMind")}</p>
    </>
  );
}
