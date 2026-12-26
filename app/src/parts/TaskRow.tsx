import type { ReactNode } from "react";
import { Link } from "react-aria-components";
import { Icon } from "./Icon";
import { Status, type TaskStatus } from "./Status";

export type Task = { id: string; number: string; title: string; status: TaskStatus; statusLabel: string; note?: string };

/** `place`: the place in the queue, which stands where the sign of the status does. */
export const TaskWords = ({ task, place }: { task: Task; place?: number }) => (
  <>
    {place ? <span className="place">{place}</span> : <Status status={task.status} label={task.statusLabel} />}
    <span className="words">{task.title}{task.note && <span className="small" data-status={task.status}>{task.note}</span>}</span>
    <span className="number">{task.number}</span>
  </>
);

/** A task in a list: its status, title, what goes on, its number. The whole row opens it. */
export const TaskRow = ({ task }: { task: Task }) => <Link className="row" href={`#/task/${task.id}`}><TaskWords task={task} /></Link>;

type GroupProps = { title: string; count?: number; href?: string; more?: string; children: ReactNode; foot?: ReactNode };

/** The tasks of one status. The heading opens the whole list; `more` says how many of it are not shown here. */
export const Group = ({ title, count, href, more, children, foot }: GroupProps) => (
  <section className="group">
    <h2>{href ? <Link href={href} className="heading">{title} <b>{count}</b><Icon name="right" /></Link> : <span className="heading">{title} <b>{count}</b></span>}</h2>
    <div className="rows">{children}</div>
    {more && href && <Link href={href} className="more">{more}<Icon name="right" /></Link>}
    {foot}
  </section>
);
