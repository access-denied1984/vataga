import { Status, type TaskStatus } from "./Status";

export type Step = { title: string; status: TaskStatus; note: string };

/** The plan of a task: what is done, what goes on, what is left. */
export const Steps = ({ steps }: { steps: Step[] }) => (
  <ol className="steps">{steps.map((one) => (
    <li key={one.title} className="row" data-status={one.status}><Status status={one.status} label={one.note} /><span className="words">{one.title}<span className="small" data-status={one.status}>{one.note}</span></span></li>
  ))}</ol>
);
