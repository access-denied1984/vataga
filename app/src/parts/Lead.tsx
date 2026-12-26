import type { ReactNode } from "react";
import { Button, type ButtonKind } from "./Button";

export type Act = { id: string; label: string; kind?: ButtonKind };
type Props = { over: string; live?: boolean; title: string; text?: string; acts?: Act[]; onAct?: (id: string) => void; children?: ReactNode };

/** The first card of a screen: what matters now and what can be done about it. With `children` the actions stand under them. */
export const Lead = ({ over, live, title, text, acts = [], onAct, children }: Props) => {
  const buttons = acts.length > 0 && <div className="acts">{acts.map((one) => <Button key={one.id} kind={one.kind} onPress={() => onAct?.(one.id)}>{one.label}</Button>)}</div>;
  return (
    <section className="lead" data-tall={children ? true : undefined}>
      <div><span className="over" data-live={live || undefined}>{over}</span><h2 tabIndex={-1}>{title}</h2>{text && <p>{text}</p>}</div>
      {children}{buttons}
    </section>
  );
};
