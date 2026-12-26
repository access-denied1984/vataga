import { type ReactNode, useState } from "react";
import { Button as Plain, Input, Link, SearchField } from "react-aria-components";
import { Form, type Outcome, type Section, type Value } from "../parts/Form";
import { Icon } from "../parts/Icon";
import { Lead } from "../parts/Lead";
import { Line } from "../parts/Line";
import { Group } from "../parts/TaskRow";
import { type Sending, useSend } from "../parts/useSend";
import { Undo } from "../parts/Undo";
import { useWords } from "../words";
import type { Around } from "./Agents";
import { Frame, type Section as Tab } from "./Frame";

type Place = { tab?: Tab; title: string; text?: string; back?: { label: string; href: string }; around: Around };
type Props = Place & { sections: Section[]; values: Record<string, Value>; onChange: (id: string, value: Value) => Sending; onAct: (id: string) => void | Promise<Outcome>; children?: ReactNode };

/** A screen of settings: of a project, of the app or of the engine. Its rows are data. */
export function Settings({ tab, title, text, back, around, children, ...form }: Props) {
  const words = useWords().form;
  const [changed, setChanged] = useState<{ id: string; was: Value; turn: number } | null>(null);
  const { failed, send } = useSend();
  // "Saved" is said only of what the engine has taken
  const change = (id: string, value: Value) => { const was = changed?.id === id ? changed.was : form.values[id]; const turn = (changed?.turn ?? 0) + 1; setChanged(null); send(form.onChange(id, value), () => setChanged({ id, was, turn })); };
  return (
    <Frame section={tab} low title={title} text={text} back={back} {...around}>
      <Form {...form} onChange={change} words={words} />{children}
      {failed && <p className="service" role="alert" data-bad>{failed}</p>}
      {changed && <Undo key={changed.turn} text={words.saved} action={words.putBack} onUndo={() => { form.onChange(changed.id, changed.was); setChanged(null); }} onGone={() => setChanged(null)} />}
    </Frame>
  );
}

/** The projects; each leads to its settings. */
export function Projects({ projects, around, onConnect }: { projects: { id: string; name: string; text: string; busy?: string }[]; around: Around; onConnect: () => void }) {
  const words = useWords().projects;
  return (
    <Frame section="projects" low title={words.title} {...around}>
      <Group title={words.connected}>
        {projects.length ? projects.map((one) => <Line key={one.id} label={one.name} detail={one.text} value={one.busy && <span className="line-pick">{one.busy}</span>} href={`#/projects/${one.id}`} />) : <p className="empty">{words.none}</p>}
        <div className="queue-foot"><Plain className="plain-button" onPress={onConnect}><Icon name="plus" />{words.connect}</Plain></div>
      </Group>
    </Frame>
  );
}

/** The steps a task goes through: shown, not changed. */
export function Flow({ steps, project, back, around }: { steps: { title: string; text?: string }[]; project: string; back: Place["back"]; around: Around }) {
  const words = useWords().projects;
  return (
    <Frame section="projects" low title={words.flow} text={project} back={back} {...around}>
      <Group title={words.steps}><ol className="steps">{steps.map((one, at) => <li key={one.title} className="row"><span className="place">{at + 1}</span><span className="words">{one.title}{one.text && <span className="small">{one.text}</span>}</span></li>)}</ol><p className="hint">{words.flowText}</p></Group>
    </Frame>
  );
}

export type Found = { id: string; label: string; place: string; href: string; /** other words it is looked for by */ also?: string };
/** Every setting by its name; the row leads to where it is changed. */
export function FindSetting({ all, back, around }: { all: Found[]; back: Place["back"]; around: Around }) {
  const words = useWords().find;
  const [query, ask] = useState("");
  const parts = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const found = all.filter((one) => parts.every((part) => `${one.label} ${one.place} ${one.also ?? ""}`.toLowerCase().includes(part)));
  return (
    <Frame low reads title={words.title} back={back} {...around}>
      <SearchField className="search" aria-label={words.title} value={query} onChange={ask}><Icon name="find" /><Input placeholder={words.placeholder} /><Plain aria-label={words.clear}>×</Plain></SearchField>
      <p className="unseen" role="status">{query && words.count(found.length)}</p>
      <section className="group">{found.length ? found.map((one) => <Line key={one.id} label={one.label} detail={one.place} href={one.href} />) : <p className="empty above">{words.nothing}</p>}</section>
    </Frame>
  );
}

export type Notice = { id: string; title: string; text?: string; at: string; status: "need" | "done" | "failed" | "queue"; href: string };
/** What waits for the owner and what he was told. */
export function Notices({ waits, told, to, around }: { waits: Notice[]; told: Notice[]; to: string; around: Around }) {
  const words = useWords();
  const rows = (all: Notice[]) => all.map((one) => <a key={one.id} className="row" href={one.href}><span className="status" data-status={one.status} /><span className="words">{one.title}{one.text && <span className="small">{one.text}</span>}</span><span className="number">{one.at}</span></a>);
  return (
    <Frame low title={words.nav.notices} {...around}>
      {waits.length > 0 && <Group title={words.notices.waits} count={waits.length}><div className="rows">{rows(waits)}</div></Group>}
      <Group title={words.notices.today}>{told.length ? <div className="rows">{rows(told)}</div> : <p className="empty">{words.notices.nothing}</p>}</Group>
      <section className="group"><Line label={words.notices.what} detail={to} href="#/settings/notices" /></section>
    </Frame>
  );
}

/** On a phone, before anything else: the owner is known by his Telegram. */
export function SignIn({ failed, bot, onTry }: { failed?: string; /** the link to the owner's own bot */ bot: string; onTry: () => void }) {
  const words = useWords().signIn;
  return (
    <main className="wide sign-in">
      <p className="logo">kochet<i /></p>
      <Lead over="Kochet" title={words.title} text={words.text}>
        {failed && <p className="wrong" role="alert">{failed}</p>}
        <div className="acts"><Link className="button" href={bot}>{words.open}</Link><Plain className="button" data-kind="quiet" onPress={onTry}>{words.again}</Plain></div>
      </Lead>
    </main>
  );
}
