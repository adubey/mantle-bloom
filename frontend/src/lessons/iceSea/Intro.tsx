import { IntroScreen } from "../Intro";

interface Props {
  failed: boolean;
  onRetry: () => void;
  onStart: () => void;
}

export function Intro({ failed, onRetry, onStart }: Props) {
  return (
    <IntroScreen title="lesson.iceSea.title" paragraphs={["iceSea.intro.p1", "iceSea.intro.p2"]}
      reading={["iceSea.intro.read1", "iceSea.intro.read2"]}
      loadError={failed ? "iceSea.failed" : null} onRetry={onRetry} onStart={onStart} />
  );
}
