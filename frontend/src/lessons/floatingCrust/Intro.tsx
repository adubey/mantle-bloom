import { IntroScreen } from "../Intro";

export function Intro({ failed, retry, start }: { failed: boolean; retry: () => void; start: () => void }) {
  return <IntroScreen title="lesson.crust.title" paragraphs={["crust.intro.rock", "crust.intro.question"]}
    reading={["crust.intro.read", "seaLevel.intro.read1"]} loadError={failed ? "common.modelNoAnswer" : null}
    onRetry={retry} onStart={start} />;
}
