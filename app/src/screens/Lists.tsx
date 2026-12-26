import { type ReactNode, useState } from "react";
import { Button, Input, Menu, MenuItem, MenuTrigger, Popover, SearchField } from "react-aria-components";
import { Icon } from "../parts/Icon";
import { Group, type Task, TaskRow } from "../parts/TaskRow";
import { useWords } from "../words";
import type { Around } from "./Agents";
import { Frame } from "./Frame";

export type TaskList = { id: string; label: string; tasks: Task[]; /** what was done before today, by days */ before?: { title: string; tasks: Task[] }[] };
type Props = { lists: TaskList[]; status: string; around: Around; onStatus: (status: string) => void; /** the queue in its order, instead of the plain rows while nothing is looked for */ children?: ReactNode };
const size = (list: TaskList) => list.tasks.length + (list.before ?? []).reduce((sum, day) => sum + day.tasks.length, 0);

/** All tasks of one status, or of all of them, with a search by the name and the number. What is found in another status is shown too. */
export function AllTasks({ lists, status, around, onStatus, children }: Props) {
  const words = useWords();
  const [query, ask] = useState("");
  const wanted = query.trim().toLowerCase().replace("#", "");
  const hits = (tasks: Task[]) => tasks.filter((one) => `${one.number} ${one.title}`.toLowerCase().includes(wanted));
  const now = lists.find((one) => one.id === status) ?? lists[0];   // an address of a list that is no more opens the first, which is all tasks
  const found = hits(now.tasks), before = (now.before ?? []).map((day) => ({ ...day, tasks: hits(day.tasks) })).filter((day) => day.tasks.length);
  const mine = new Set([now.tasks, ...(now.before ?? []).map((day) => day.tasks)].flat().map((one) => one.id));
  const others = wanted ? [...new Map(lists.flatMap((one) => hits([one.tasks, ...(one.before ?? []).map((day) => day.tasks)].flat())).filter((one) => !mine.has(one.id)).map((one) => [one.id, one])).values()] : [];
  const nothing = !found.length && !before.length && !others.length;
  return (
    <Frame section="tasks" low reads={!children} title={now.label} back={{ label: words.nav.tasks, href: "#/" }} {...around}>
      <SearchField className="search" aria-label={words.lists.find} value={query} onChange={ask}><Icon name="find" /><Input placeholder={words.lists.placeholder} /><Button aria-label={words.find.clear}>×</Button></SearchField>
      <p className="unseen" role="status">{wanted && words.lists.found(found.length + others.length + before.reduce((sum, day) => sum + day.tasks.length, 0))}</p>
      <nav className="chips" aria-label={words.lists.other}>{lists.map((one) => <Button key={one.id} aria-pressed={one.id === now.id} onPress={() => onStatus(one.id)}>{one.label} <span className="count">{size(one)}</span></Button>)}</nav>
      <section className="group">
        <div className="status-line"><span>{now.label} <span className="count">{size(now)}</span></span>
          <MenuTrigger><Button className="text-button">{words.lists.other}<Icon name="down" /></Button><Popover className="menu" placement="bottom end"><Menu aria-label={words.lists.other} selectionMode="single" selectedKeys={[now.id]} onAction={(key) => onStatus(String(key))}>{lists.map((one) => <MenuItem key={one.id} id={one.id} textValue={one.label} className="menu-item">{one.label}, {size(one)}</MenuItem>)}</Menu></Popover></MenuTrigger>
        </div>
        {!wanted && children ? children : found.length ? <div className="rows">{found.map((one) => <TaskRow key={one.id} task={one} />)}</div> : (nothing || !wanted) && <p className="empty">{wanted ? words.connect.notFound : words.lists.none}</p>}
      </section>
      {before.map((day) => <Group key={day.title} title={day.title} count={day.tasks.length}>{day.tasks.map((one) => <TaskRow key={one.id} task={one} />)}</Group>)}
      {others.length > 0 && <Group title={words.lists.elsewhere} count={others.length}>{others.map((one) => <TaskRow key={one.id} task={one} />)}</Group>}
    </Frame>
  );
}

export type Entry = { id: string; at: string; text: string; /** what the owner or an agent wrote */ more?: string };
/** All that happened with a task, the newest first. */
export function Journal({ task, taskHref, days, around }: { task: string; taskHref: string; days: { title: string; entries: Entry[] }[]; around: Around }) {
  const words = useWords();
  return (
    <Frame section="tasks" low reads title={words.task.journal} text={task} back={{ label: words.lists.task, href: taskHref }} {...around}>
      {days.map((day) => <Group key={day.title} title={day.title}><ol className="journal">{day.entries.map((one) => <li key={one.id}>{one.more ? <details><summary><span>{one.text}</span><time>{one.at}</time><Icon name="down" /></summary><p>{one.more}</p></details> : <><span>{one.text}</span><time>{one.at}</time></>}</li>)}</ol></Group>)}
    </Frame>
  );
}
