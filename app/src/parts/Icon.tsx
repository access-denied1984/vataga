const SHAPES = {
  tasks: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  agents: "M12 4a4 4 0 1 0 0 8a4 4 0 0 0 0-8M4 20c1.500-4 4.500-5.500 8-5.500s6.500 1.500 8 5.500",
  projects: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  report: "M5 20V11M12 20V4M19 20v-6",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.500 2h-15zM10 21h4",
  settings: "M4 7h9M19 7h1M4 17h1M11 17h9M16 4.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 0 0 0-5M8 14.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 0 0 0-5",
  plus: "M12 5v14M5 12h14", minus: "M5 12h14", pause: "M9 6v12M15 6v12", play: "M8 5l11 7l-11 7z", right: "m9 6 6 6-6 6", back: "m15 6-6 6 6 6", ok: "m6 12.500 4 4 8-9", down: "m7 10 5 5 5-5", find: "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14M16 16l4 4", grip: "M5 9.500h14M5 14.500h14",
} as const;
export type IconName = keyof typeof SHAPES;

export const Icon = ({ name }: { name: IconName }) => <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d={SHAPES[name]} /></svg>;
