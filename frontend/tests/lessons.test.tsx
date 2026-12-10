import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { LessonSlider } from "../src/lessons/Control";
import { lessonSlug, LESSONS } from "../src/lessons/lessonCatalog";
import { formatSigned, nextIndex, previousIndex } from "../src/lessons/stepMath";
import { landGainPercent, landLossPercent, millionKm2 } from "../src/lessons/seaLevel/seaLevelModel";
import { Wizard, type WizardStep } from "../src/lessons/Wizard";

afterEach(cleanup);

describe("lesson helpers", () => {
  it("clamps step movement", () => {
    assert.equal(nextIndex(2, 3), 2);
    assert.equal(nextIndex(0, 3), 1);
    assert.equal(previousIndex(0), 0);
    assert.equal(previousIndex(2), 1);
  });

  it("writes the sign of a sea level", () => {
    assert.equal(formatSigned(100), "+100");
    assert.equal(formatSigned(0), "0");
    assert.equal(formatSigned(-120), "-120");
  });

  it("reads the lesson from the path", () => {
    assert.equal(lessonSlug("/lessons"), null);
    assert.equal(lessonSlug("/lessons/"), null);
    assert.equal(lessonSlug("/lessons/sea-level"), "sea-level");
    assert.equal(lessonSlug("/lessons/sea-level/"), "sea-level");
    assert.ok(LESSONS.some((l) => l.slug === "sea-level"));
  });

  it("gives land lost as a share of today's land", () => {
    assert.equal(Math.round(landLossPercent(140.9e6, 118.9e6)), 16);
    assert.ok(landLossPercent(140.9e6, 163.4e6) < 0);
    assert.equal(landLossPercent(0, 5), 0);
    // Measured against today's land, not the larger lowered-sea total.
    assert.equal(Math.round(landGainPercent(140.9e6, 163.4e6)), 16);
    assert.equal(millionKm2(140.91e6), "140.9");
  });
});

describe("Wizard", () => {
  function Harness({ canContinue }: { canContinue: boolean }) {
    const [index, setIndex] = useState(0);
    const steps: WizardStep[] = [
      { title: "First", prompt: "Do the first thing.", canContinue },
      { title: "Second", prompt: "Do the second thing." },
    ];
    return <Wizard title="Test lesson" steps={steps} index={index} onIndex={setIndex} stage={<p>the stage</p>} />;
  }

  it("shows one step at a time and moves with Next and Back", () => {
    render(<Harness canContinue />);
    assert.ok(screen.getByText("Do the first thing."));
    assert.equal(screen.queryByText("Do the second thing."), null);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText("Do the second thing."));
    assert.equal(screen.queryByRole("button", { name: "Next" }), null);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    assert.ok(screen.getByText("Do the first thing."));
  });

  it("holds Next until the step's task is done", () => {
    render(<Harness canContinue={false} />);
    assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, true);
  });
});

describe("LessonSlider", () => {
  it("names the control, explains it and reports changes", () => {
    const seen: number[] = [];
    render(
      <LessonSlider label="Sea level" icon="wave" unit="m" tip="How high the ocean sits." value={100}
        min={-150} max={250} step={10} onChange={(v) => seen.push(v)} />,
    );
    assert.ok(screen.getByText("Sea level"));
    assert.ok(screen.getByRole("tooltip").textContent?.includes("How high the ocean sits."));
    assert.ok(screen.getByText("+100 m"));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "30" } });
    assert.deepEqual(seen, [30]);
  });
});
