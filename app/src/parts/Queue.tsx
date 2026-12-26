import { Sortable, type SortWords } from "./Sortable";
import { type Task, TaskWords } from "./TaskRow";

type Props = { tasks: Task[]; shown?: number; words: SortWords; onOrder: (ids: string[]) => void; onRemove: (id: string) => void };

/** The queue in its order; a row opens its task. */
export const Queue = ({ tasks, ...rest }: Props) => (
  <Sortable items={tasks} {...rest} render={(task, place) => <a className="open" href={`#/task/${task.id}`}><TaskWords task={task} place={place} /></a>} />
);
