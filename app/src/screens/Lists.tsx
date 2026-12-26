import { type ReactNode, useState } from "react";
import { Button, Input, Menu, MenuItem, MenuTrigger, Popover, SearchField } from "react-aria-components";
import { Icon } from "../parts/Icon";
import { Group, type Task, TaskRow } from "../parts/TaskRow";
import { useWords } from "../words";
import type { Around } from "./Agents";
import { Frame } from "./Frame";

type Props = { statuses: { id: string; label: string; count: number }[]; status: string; tasks: Task[]; around: Around; onStatus: (status: string) => void; /** the queue in its order, instead of the plain rows while nothing is looked for */ children?: ReactNode };

/** All tasks of one status, or of all of them, with a search by the name and the number. */
export function AllTasks({ statuses, status, tasks, around, onStatus, children }: Props) {
  const words = useWords();
  const [query, ask] = useState("");
  const wanted = query.trim().toLowerCase().replace("#", "");
  const found = tasks.filter((one) => `${one.number} ${one.title}`.toLowerCase().includes(wanted));
  const now = statuses.find((one) => one.id === status)!;
  return (
    <Frame section="tasks" low title={now.label} back={{ label: words.nav.tasks, href: "#/" }} {...around}>
      <SearchField className="search" aria-label={words.lists.find} value={query} onChange={ask}><Icon name="find" /><Input placeholder={words.lists.placeholder} /><Button aria-label={words.find.clear}>×</Button></SearchField>
      <p className="unseen" role="status">{wanted && words.lists.found(found.length)}</p>
      <section className="group">
        <div className="status-line"><span>{now.label} <span className="count">{now.count}</span></span>
          <MenuTrigger><Button className="text-button">{words.lists.other}<Icon name="down" /></Button><Popover className="menu" placement="bottom end"><Menu aria-label={words.lists.other} selectionMode="single" selectedKeys={[status]} onAction={(key) => onStatus(String(key))}>{statuses.map((one) => <MenuItem key={one.id} id={one.id} textValue={one.label} className="menu-item">{one.label}, {one.count}</MenuItem>)}</Menu></Popover></MenuTrigger>
        </div>
        {!wanted && children ? children : found.length ? <div className="rows">{found.map((one) => <TaskRow key={one.id} task={one} />)}</div> : <p className="empty">{wanted ? words.connect.notFound : words.lists.none}</p>}
      </section>
    </Frame>
  );
}

export type Entry = { id: string; at: string; text: string; /** what the owner or an agent wrote */ more?: string };
/** All that happened with a task, the newest first. */
export function Journal({ task, taskHref, days, around }: { task: string; taskHref: string; days: { title: string; entries: Entry[] }[]; around: Around }) {
  const words = useWords();
  return (
    <Frame section="tasks" low title={words.task.journal} text={task} back={{ label: words.lists.task, href: taskHref }} {...around}>
      {days.map((day) => <Group key={day.title} title={day.title}><ol className="journal">{day.entries.map((one) => <li key={one.id}>{one.more ? <details><summary><span>{one.text}</span><time>{one.at}</time><Icon name="down" /></summary><p>{one.more}</p></details> : <><span>{one.text}</span><time>{one.at}</time></>}</li>)}</ol></Group>)}
    </Frame>
  );
}
