import { useState } from "react";
import { Button, Link, Menu, MenuItem, MenuTrigger, Popover } from "react-aria-components";
import { Button as Act } from "../parts/Button";
import { Icon } from "../parts/Icon";
import { Queue } from "../parts/Queue";
import { Choice, Sheet } from "../parts/Sheet";
import type { TaskStatus } from "../parts/Status";
import { Stepper } from "../parts/Stepper";
import { Group, TaskRow } from "../parts/TaskRow";
import { useWords } from "../words";
import type { Words } from "../words/en";
import { Frame } from "./Frame";

export type Line = { id: string; number: string; title: string; note?: string };
export type Pause = "soft" | "hard";
export type Problem = { title: string; text: string; minutes: number; actions: { id: string; label: string }[] };
export type HomeData = {
  need: Line[]; failed: Line[]; run: Line[]; held: Line[]; queue: Line[]; done: Line[];
  agents: number; paused?: Pause; problem?: Problem; offlineSince?: string; projects: { id: string; name: string }[]; project?: string;
};
export type HomeActions = {
  onOrder: (ids: string[]) => void; onRemove: (id: string) => void; onAgents: (count: number) => void; onPause: (pause?: Pause) => void;
  onAdd: () => void; onProject: (id?: string) => void; onProblem: (action: string) => void;
};

const SHOWN = 3;

/** The one thing the owner has to know first, from the most to the least pressing. */
function heading(data: HomeData, words: Words["head"]): [string, string] {
  if (data.offlineSince) return [words.offline, words.offlineText(data.offlineSince)];
  if (data.paused) return [words.paused, data.paused === "soft" && data.run.length ? words.pausedSoft : words.pausedHard];
  if (data.problem) return [words.stopped, words.stoppedText(data.problem.minutes)];
  if (data.need.length) return [words.need, words.needText(data.need.length)];
  if (data.run.length) return [words.run, words.runText];
  return data.queue.length ? [words.soon, words.soonText] : [words.done, words.doneText];
}

export function Home({ data, ...on }: { data: HomeData } & HomeActions) {
  const words = useWords();
  const [asksPause, askPause] = useState(false);
  const [title, text] = heading(data, words.head);
  const tasks = (lines: Line[], status: TaskStatus) => lines.map((line) => ({ ...line, status, statusLabel: words.status[status] }));
  const more = (lines: Line[]) => (lines.length > SHOWN ? words.groups.more(lines.length - SHOWN) : undefined);
  const group = (id: "need" | "failed" | "run" | "held" | "done", status: TaskStatus, name = words.groups[id]) => data[id].length > 0 && (
    <Group title={name} count={data[id].length} href={`#/all/${id}`} more={more(data[id])}>{tasks(data[id].slice(0, SHOWN), status).map((task) => <TaskRow key={task.id} task={task} />)}</Group>
  );
  const pause = () => (data.paused ? on.onPause() : data.run.length ? askPause(true) : on.onPause("hard"));
  const choose = (kind: Pause) => { askPause(false); on.onPause(kind); };
  // the rest of the queue is not shown here, but it keeps its places behind what is
  const order = (ids: string[]) => on.onOrder([...ids, ...data.queue.slice(SHOWN).map((line) => line.id)]);

  const scope = data.projects.length > 1 && (
    <MenuTrigger>
      <Button className="scope" aria-label={words.head.chooseProject}>{data.projects.find((one) => one.id === data.project)?.name ?? words.head.allProjects}<Icon name="down" /></Button>
      <Popover className="menu" placement="bottom start">
        <Menu aria-label={words.head.chooseProject} selectionMode="single" selectedKeys={[data.project ?? "all"]} onAction={(key) => on.onProject(key === "all" ? undefined : String(key))}>
          <MenuItem id="all" className="menu-item">{words.head.allProjects}</MenuItem>
          {data.projects.map((one) => <MenuItem key={one.id} id={one.id} className="menu-item">{one.name}</MenuItem>)}
        </Menu>
      </Popover>
    </MenuTrigger>
  );

  return (
    <Frame section="tasks" title={title} text={text} waiting={data.need.length} paused={!!data.paused} dim={!!(data.problem || data.offlineSince || data.paused)} offline={!!data.offlineSince} scope={scope} onPause={pause} onAdd={on.onAdd}>
      {data.problem && !data.offlineSince && (
        <section className="problem">
          <span className="small">{words.problem.label}</span><h2>{data.problem.title}</h2>
          <p>{data.problem.text} {data.held.length > 0 && words.problem.waiting(data.held.length)}</p>
          <div className="acts">{data.problem.actions.map((one, at) => <Act key={one.id} kind={at ? "quiet" : "main"} onPress={() => on.onProblem(one.id)}>{one.label}</Act>)}</div>
        </section>
      )}
      {group("need", "need")}
      {group("failed", "failed")}
      {group("run", data.paused === "hard" ? "queue" : "run", data.paused === "hard" ? words.groups.interrupted : undefined)}
      {group("held", "queue")}
      <Group
        title={words.groups.queue} count={data.queue.length} href="#/all/queue" more={more(data.queue)}
        foot={!data.offlineSince && <div className="queue-foot">
          <Button className="plain-button" onPress={on.onAdd}><Icon name="plus" />{words.queue.add}</Button>
          <Stepper label={words.queue.agents} less={words.queue.fewer} more={words.queue.more} value={data.agents} onChange={on.onAgents} />
        </div>}
      >
        {data.offlineSince ? tasks(data.queue.slice(0, SHOWN), "queue").map((task) => <TaskRow key={task.id} task={task} />) : data.queue.length ? <Queue tasks={tasks(data.queue.slice(0, SHOWN), "queue")} words={words.queue} onOrder={order} onRemove={on.onRemove} /> : <p className="empty">{words.groups.queueEmpty}</p>}
      </Group>
      {group("done", "done")}
      <Link href="#/all" className="group more-tasks"><span>{words.all.title}<span className="small">{words.all.text}</span></span><Icon name="right" /></Link>
      <Sheet title={words.pause.title} text={words.pause.text(data.run.length)} isOpen={asksPause} onClose={() => askPause(false)}>
        <Choice label={words.pause.soft} detail={words.pause.softText} onPress={() => choose("soft")} />
        <Choice label={words.pause.hard} detail={words.pause.hardText} onPress={() => choose("hard")} />
        <Button className="plain-button" onPress={() => askPause(false)}>{words.pause.cancel}</Button>
      </Sheet>
    </Frame>
  );
}
