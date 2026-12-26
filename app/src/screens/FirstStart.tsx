import { Button } from "react-aria-components";
import { Icon } from "../parts/Icon";
import { Group } from "../parts/TaskRow";
import { useWords } from "../words";
import { Frame } from "./Frame";

export type StartStep = "project" | "model" | "task";
type Props = { project?: string; models: string[]; /** a model that may check the work is there */ checked: boolean; onStep: (step: StartStep) => void };

/** The first start: what the app does, and three steps. A step that is done is opened again to change it. */
export function FirstStart({ project, models, checked, onStep }: Props) {
  const words = useWords().start;
  const now: StartStep = !project ? "project" : !checked ? "model" : "task";
  const order: StartStep[] = ["project", "model", "task"];
  const text = { project: project ?? words.projectText, model: models.length ? (checked ? models.join(", ") : words.needsChecker(models.join(", "))) : words.modelText, task: words.taskText };
  return (
    <Frame section="tasks" title={words.title} waiting={0} notices={0} paused={false} onPause={() => {}} onAdd={() => onStep(now)} bare>
      <p className="start-text">{words.text}</p>
      <Group title={words.steps}>
        {order.map((id) => {
          const done = order.indexOf(id) < order.indexOf(now);
          return <Button key={id} className="line" isDisabled={order.indexOf(id) > order.indexOf(now)} onPress={() => onStep(id)}><span className="line-words">{words[id]}<span className="small">{text[id]}</span></span>{done ? <><span className="line-pick">{id === "model" ? words.add : words.change}</span><Icon name="ok" /></> : <Icon name="right" />}</Button>;
        })}
        <p className="hint">{words.needs}</p>
      </Group>
    </Frame>
  );
}
