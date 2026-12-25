// The questions' choices and their answers (#1219). The answers mix model results and textbook facts, so nothing is scored.

import type { MessageKey } from "../i18n";
import type { SiteKind } from "./meltingModel";
import type { VolcanoShape } from "./VolcanoSketch";

export const KIND_NAME: Record<SiteKind, MessageKey> = {
  ridge: "melting.kind.ridge", trench: "melting.kind.trench", hotspot: "melting.kind.hotspot",
};

export type Cause = "drop" | "hot" | "water" | "slabMelts";
export type Guess = "heats" | "water" | "rubs" | "drop";

export const GUESS_OPTIONS: { id: Guess; label: MessageKey }[] = [
  { id: "heats", label: "melting.guess.heats" },
  { id: "water", label: "melting.guess.water" },
  { id: "rubs", label: "melting.guess.rubs" },
  { id: "drop", label: "melting.guess.drop" },
];
export const GUESS_ANSWER: Guess = "water";

export const CAUSE_LABEL: Record<Cause, MessageKey> = {
  drop: "melting.cause.drop", hot: "melting.cause.hot", water: "melting.cause.water", slabMelts: "melting.cause.slabMelts",
};
export const SHAPE_LABEL: Record<VolcanoShape, MessageKey> = {
  fissure: "melting.shape.fissure", shield: "melting.shape.shield", composite: "melting.shape.composite",
};

export const ANSWERS: Record<SiteKind, { cause: Cause; shape: VolcanoShape }> = {
  ridge: { cause: "drop", shape: "fissure" },
  trench: { cause: "water", shape: "composite" },
  hotspot: { cause: "hot", shape: "shield" },
};

export type Picks = Record<SiteKind, { cause: Cause | ""; shape: VolcanoShape | "" }>;
export const NO_PICKS: Picks = { ridge: { cause: "", shape: "" }, trench: { cause: "", shape: "" }, hotspot: { cause: "", shape: "" } };
