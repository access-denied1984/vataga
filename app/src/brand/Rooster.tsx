import rows from "./rooster.json";

const COLOURS: Record<string, string> = { A: "#D8392B", X: "#17130F", W: "#fff", P: "#17130F", B: "#E39A2D", L: "#E39A2D" };

/** The rooster of the brand, cell by cell. Its colours are the brand's and no theme changes them. */
export const Rooster = () => (
  <svg className="rooster" viewBox="0 0 25 22" shapeRendering="crispEdges" aria-hidden="true">
    {rows.flatMap((line, y) => [...line].map((cell, x) => cell !== "." && <rect key={`${x} ${y}`} x={x} y={y} width="1" height="1" fill={COLOURS[cell]} />))}
  </svg>
);
