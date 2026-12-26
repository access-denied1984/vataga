import { Button } from "react-aria-components";
import { Icon } from "./Icon";
import { Sortable, type SortWords } from "./Sortable";
import { Stepper } from "./Stepper";
import { type Task, TaskWords } from "./TaskRow";

type Props = { tasks: Task[]; shown?: number; words: SortWords; onOrder: (ids: string[]) => void; onRemove: (id: string) => void };

/** The queue in its order; a row opens its task. */
export const Queue = ({ tasks, ...rest }: Props) => (
  <Sortable items={tasks} {...rest} render={(task, place) => <a className="open" href={`#/task/${task.id}`}><TaskWords task={task} place={place} /></a>} />
);

type FootProps = { words: { add: string; agents: string; fewer: string; more: string }; agents: number; most?: number; onAdd: () => void; onAgents: (count: number) => void };
/** What stands under the queue wherever it is shown. */
export const QueueFoot = ({ words, agents, most = 20, onAdd, onAgents }: FootProps) => (
  <div className="queue-foot"><Button className="plain-button" onPress={onAdd}><Icon name="plus" />{words.add}</Button><Stepper label={words.agents} less={words.fewer} more={words.more} value={agents} max={most} onChange={onAgents} /></div>
);
