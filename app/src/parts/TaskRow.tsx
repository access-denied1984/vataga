import type { ReactNode } from "react";
import { Link } from "react-aria-components";
import { Status, type TaskStatus } from "./Status";

export type Task = { id: string; number: string; title: string; status: TaskStatus; statusLabel: string; note?: string };

export const TaskWords = ({ task }: { task: Task }) => (
  <><Status status={task.status} label={task.statusLabel} /><span className="words">{task.title}{task.note && <span className="small">{task.note}</span>}</span><span className="number">{task.number}</span></>
);

/** A task in a list: its status, title, what goes on, its number. The whole row opens it. */
export const TaskRow = ({ task }: { task: Task }) => <Link className="row" href={`#/task/${task.id}`}><TaskWords task={task} /></Link>;

export const Group = ({ title, count, children }: { title: string; count: number; children: ReactNode }) => (
  <section className="group"><h2>{title} <b>{count}</b></h2>{children}</section>
);
