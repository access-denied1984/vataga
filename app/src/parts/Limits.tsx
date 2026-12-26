import { Meter } from "react-aria-components";

export type Limit = { label: string; left: number };

/** What is left of each limit of a subscription, in per cent. */
export const Limits = ({ limits }: { limits: Limit[] }) => (
  <span className="limits">{limits.map((one) => (
    <Meter key={one.label} aria-label={one.label} value={one.left} className="limit">{({ valueText }) => <><span>{one.label}</span><i><i style={{ width: `${one.left}%` }} data-low={one.left < 25 || undefined} /></i><b>{valueText}</b></>}</Meter>
  ))}</span>
);
