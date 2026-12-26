import type { ReactNode } from "react";
import { Button, Link } from "react-aria-components";
import { Icon } from "./Icon";

type Props = { label: string; detail?: ReactNode; live?: boolean; value?: ReactNode; danger?: boolean; href?: string; outside?: boolean; /** it opens a sheet */ opens?: boolean; onPress?: () => void };

/** A row that leads somewhere (`href`) or does something (`onPress`). */
export function Line({ label, detail, live, value, danger, href, outside, opens, onPress }: Props) {
  const inside = <><span className="line-words">{label}{detail && <span className="small" data-status={live ? "run" : undefined}>{detail}</span>}</span>{value && <span className="line-value">{value}</span>}{(href || opens) && <Icon name="right" />}</>;
  return href ? <Link className="line" href={href} target={outside ? "_blank" : undefined}>{inside}</Link> : <Button className="line" data-danger={danger || undefined} onPress={onPress}>{inside}</Button>;
}
