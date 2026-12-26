import { useState } from "react";
import { Button } from "react-aria-components";
import { Icon } from "./Icon";
import { Sortable, type SortWords } from "./Sortable";
import { Stepper } from "./Stepper";
import { type Task, TaskWords } from "./TaskRow";
import { Undo } from "./Undo";

type Props = { tasks: Task[]; shown?: number; words: SortWords & { removed: string; putBack: string }; empty: string; onOrder: (ids: string[]) => void; onRemove: (id: string) => void; onReturn: (id: string, at: number) => void };

/** The queue in its order; a row opens its task. What is taken out can be put back to its place, wherever the queue is shown. */
export function Queue({ tasks, empty, onRemove, onReturn, ...rest }: Props) {
  const [removed, setRemoved] = useState<{ id: string; at: number } | null>(null);
  const remove = (id: string) => { setRemoved({ id, at: tasks.findIndex((one) => one.id === id) }); onRemove(id); };
  return (
    <>
      {tasks.length ? <Sortable items={tasks} {...rest} onRemove={remove} render={(task, place) => <a className="open" href={`#/task/${task.id}`}><TaskWords task={task} place={place} /></a>} /> : <p className="empty">{empty}</p>}
      {removed && <Undo key={removed.id} text={rest.words.removed} action={rest.words.putBack} onUndo={() => { onReturn(removed.id, removed.at); setRemoved(null); }} onGone={() => setRemoved(null)} />}
    </>
  );
}

type FootProps = { words: { add: string; agents: string; fewer: string; more: string }; agents: number; most?: number; onAdd: () => void; onAgents: (count: number) => void };
/** What stands under the queue wherever it is shown. */
export const QueueFoot = ({ words, agents, most = 20, onAdd, onAgents }: FootProps) => (
  <div className="queue-foot"><Button className="plain-button" onPress={onAdd}><Icon name="plus" />{words.add}</Button><Stepper label={words.agents} less={words.fewer} more={words.more} value={agents} max={most} onChange={onAgents} /></div>
);
