// A few plain line icons for lesson controls, so a control's name and its picture agree (#1225).

const PATHS = {
  wave: "M2 12c3-4 5-4 8 0s5 4 8 0 3-2 4-2M2 18c3-4 5-4 8 0s5 4 8 0 3-2 4-2",
  info: "M12 8h.01M11 12h1v5h1",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name }: { name: IconName }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
