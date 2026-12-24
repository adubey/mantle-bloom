// The water lesson's opening screen (#1220). The wording is a draft pending the owner's approval; Start is never held
// back, and the first two answers are asked for as soon as this shows. The student also chooses the planet here: Earth
// (the default, already loading) or a made-up one. The choice is fixed once the lesson starts.

import { useEffect, useRef } from "react";
import { Choices } from "../Choices";
import { IntroScreen } from "../Intro";
import { t } from "../i18n";
import type { WaterView } from "./useWater";
import { WATER_PLANETS, type WaterPlanet } from "./waterModel";
import { PLANET_HELP, PLANET_NAME, PLANET_PICTURE } from "./waterText";

// `refocus`: the student has just chosen a planet, which restarts this screen's session and so replaces its buttons; the
// chosen one gets the focus back, so a keyboard user is not sent to the top of the page.
export function Intro({ water, planet, onPlanet, onStart, refocus }: { water: WaterView; planet: WaterPlanet; onPlanet: (planet: WaterPlanet) => void; onStart: () => void; refocus: boolean }) {
  const choiceRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (refocus) choiceRef.current?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]')?.focus();
  }, [refocus]);
  return (
    <IntroScreen title="water.intro.title" paragraphs={["water.intro.p1", "water.intro.p2"]}
      reading={["water.intro.read1", "water.intro.read2"]}
      loadError={water.incompatible ? "water.error.incompatible" : water.error ? "common.modelNoAnswer" : null}
      onRetry={water.incompatible ? water.reload : water.retry} onStart={onStart}>
      <section ref={choiceRef} className="lesson-planet-choice" aria-labelledby="water-planet-title">
        <h2 id="water-planet-title">{t("water.planet.title")}</h2>
        <Choices options={WATER_PLANETS.map((id) => ({ id, label: PLANET_NAME[id], picture: PLANET_PICTURE[id] }))} value={planet} onChange={onPlanet} />
        <p className="lesson-note" role="status">{t(PLANET_HELP[planet])}</p>
      </section>
    </IntroScreen>
  );
}
