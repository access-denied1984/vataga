import { type ReactNode, useRef, useState } from "react";
import { Button as Plain, TextArea, TextField } from "react-aria-components";
import { Button } from "../parts/Button";
import { Field } from "../parts/Field";
import { Icon } from "../parts/Icon";
import { Pick, type PickOption, SheetEnd } from "../parts/Pick";
import { Choice, Sheet } from "../parts/Sheet";
import { Switch } from "../parts/Switch";
import { answered, type Sending, useSend } from "../parts/useSend";
import { useWords } from "../words";

/** What the engine says of a try: what it found, or what is wrong and whether a sign-in would help. */
export type Answer = { ok: true; facts: string[] } | { ok: false; text: string; signIn?: boolean };
type Window = { isOpen: boolean; onClose: () => void };

/** Asks the engine and keeps where it stands; an answer that comes after the owner went another way is dropped. */
function useTry() {
  const [state, set] = useState<"idle" | "busy" | Answer>("idle");
  const last = useRef(0);
  const { noAnswer } = useWords().form;
  const reset = () => { last.current++; set("idle"); };
  // `then`: this was a step on the way, what comes next is not its facts
  const ask = (answer: Promise<Answer>, then?: () => void) => { const mine = ++last.current; set("busy"); answered(answer, noAnswer).then((one) => { if (mine !== last.current) return; if (one.ok && then) { set("idle"); then(); } else set(one); }); };
  return { busy: state === "busy", facts: typeof state === "object" && state.ok ? state.facts : undefined, failed: typeof state === "object" && !state.ok ? state : undefined, step: typeof state === "string" ? state : JSON.stringify(state), ask, reset };
}
const Facts = ({ facts }: { facts: string[] }) => <ul className="checks facts" role="status">{facts.map((one) => <li key={one}><Icon name="ok" />{one}</li>)}</ul>;
const Busy = ({ children }: { children: ReactNode }) => <p className="busy" role="status">{children}</p>;

type ProjectProps = Window & { /** on the first start a wrong one can be put right */ replaces?: boolean; phone?: boolean; check: (address: string) => Promise<Answer>; signIn: () => Promise<Answer>; onFolder?: () => void; /** to change the branch or the check that was found */ onTune: () => void; next: string; onNext: () => void };
/** A folder or an address becomes a project: the branch, the tasks and the check are found by the engine. */
export function ConnectProject({ isOpen, onClose, replaces, phone, check, signIn, onFolder, onTune, next, onNext }: ProjectProps) {
  const words = useWords().connect;
  const [address, write] = useState("");
  const { busy, facts, failed, step, ask, reset } = useTry();
  const go = () => { if (address.trim() && !busy) ask(check(address.trim())); };
  const end = (what: () => void) => { if (facts) { reset(); write(""); } what(); };   // what is connected is not shown again the next time
  return (
    <Sheet title={facts ? words.connected : replaces ? words.otherProject : words.project} text={facts ? undefined : words.projectText} isOpen={isOpen} onClose={() => end(onClose)} step={step}>
      {facts ? <><Facts facts={facts} /><div className="acts sheet-acts"><Button onPress={() => end(onNext)}>{next}</Button><Button kind="quiet" onPress={() => end(onTune)}>{words.tune}</Button></div></> : <>
        <div className="sheet-field">
          <Field label={words.address} placeholder={words.addressExample} value={address} onChange={(text) => { write(text); reset(); }} error={failed?.text} autoComplete="off" onEnter={go} />
        </div>
        {busy && <Busy>{words.checking}</Busy>}
        <div className="acts sheet-acts">{failed?.signIn && <Button onPress={() => ask(signIn(), go)}>{words.signInTracker}</Button>}<Button kind={failed?.signIn ? "quiet" : undefined} isDisabled={!address.trim() || busy} onPress={go}>{words.check}</Button>{!phone && onFolder && <Button kind="quiet" onPress={onFolder}>{words.folder}</Button>}</div>
      </>}
      <SheetEnd label={words.close} onPress={() => end(onClose)} />
    </Sheet>
  );
}

export type ModelKind = "found" | "subscription" | "key" | "local";
export type ModelChoice = { kind: ModelKind; service?: string; secret?: string; roles: string[] };
type ModelProps = Window & {
  first?: boolean; phone?: boolean; /** a program on this computer that is signed in already */ found?: string; services: { id: string; name: string }[]; roles: { id: string; name: string; text: string; /** a local model is good enough for it */ local?: boolean }[];
  signIn: (service: string) => Promise<Answer>; connect: (choice: ModelChoice) => Promise<Answer>; next: string; onNext: () => void;
};
/** A subscription, a key or a local model: how it signs in, which roles it gets, and what the engine says of it. */
export function ConnectModel({ isOpen, onClose, first, phone, found, services, roles, signIn, connect, next, onNext }: ModelProps) {
  const words = useWords().connect;
  const [kind, setKind] = useState<ModelKind>();
  const [service, setService] = useState<string>();
  const [signed, setSigned] = useState(false);
  const [secret, write] = useState("");
  const [off, setOff] = useState<string[]>([]);
  const { busy, facts, failed, step, ask, reset } = useTry();
  const other = () => { setKind(undefined); setService(undefined); setSigned(false); write(""); setOff([]); reset(); };
  const usable = roles.filter((one) => kind !== "local" || one.local);
  const name = services.find((one) => one.id === service)?.name;
  const ready = kind === "found" || (kind === "subscription" ? signed : !!secret.trim());
  const end = (what: () => void) => { if (facts) other(); what(); };
  const go = () => ready && !busy && ask(connect({ kind: kind!, service, secret: secret.trim() || undefined, roles: (first ? usable : usable.filter((one) => !off.includes(one.id))).map((one) => one.id) }));
  const enter = () => ask(signIn(service!), () => setSigned(true));
  const kinds: [ModelKind, string, string | undefined][] = [...(found ? [["found", found, words.found] as [ModelKind, string, string]] : []), ["subscription", found ? words.otherSubscription : words.subscription, words.subscriptionText], ["key", words.key, words.keyText], ["local", words.local, phone ? words.localPhone : words.localText]];
  const title = !kind ? words.model : kind === "subscription" && !service ? words.whose : kind === "found" ? found! : kind === "subscription" ? words.subscriptionOf(name!) : kind === "key" ? words.key : words.local;
  return (
    <Sheet title={facts ? words.connected : title} isOpen={isOpen} onClose={() => end(onClose)} step={[kind, service, signed, step].join()}>
      {facts ? <><Facts facts={facts} /><div className="acts sheet-acts"><Button onPress={() => end(onNext)}>{next}</Button></div></>
        : !kind ? <div className="choices">{kinds.map(([id, label, detail]) => (id === "local" && phone ? <div key={id} className="choice off"><b>{label}</b><span className="small">{detail}</span></div> : <Choice key={id} label={label} detail={detail} onPress={() => setKind(id)} />))}</div>
        : kind === "subscription" && !service ? <div className="choices">{services.map((one) => <Choice key={one.id} label={one.name} onPress={() => setService(one.id)} />)}</div>
        : <>
          {kind === "subscription" && !signed && <><p>{words.signInText}</p>{failed && <p className="wrong" role="alert">{failed.text}</p>}<div className="acts sheet-acts"><Button isDisabled={busy} onPress={enter}>{failed ? words.signInAgain : words.signIn}</Button></div></>}
          {kind === "subscription" && signed && <Facts facts={[words.signed]} />}
          {(kind === "key" || kind === "local") && <div className="sheet-field"><Field label={kind === "key" ? words.keyLabel : words.localLabel} type={kind === "key" ? "password" : "text"} hint={kind === "key" ? words.keyHint : undefined} placeholder={kind === "local" ? "http://127.0.0.1:8080/v1" : undefined} value={secret} onChange={(text) => { write(text); reset(); }} error={failed?.text} autoComplete="off" onEnter={go} /></div>}
          {(kind !== "subscription" || signed) && <>
            {first ? <p>{kind === "local" ? words.firstLocal : words.firstRoles}</p> : <><h3 className="sheet-part">{words.roles}</h3><div className="sheet-list">{usable.map((one) => <Switch key={one.id} label={one.name} hint={one.text} isSelected={!off.includes(one.id)} onChange={(on) => setOff(on ? off.filter((id) => id !== one.id) : [...off, one.id])} />)}</div>{kind === "local" && <p>{words.weak}</p>}</>}
            {(kind === "subscription" || kind === "found") && failed && <p className="wrong" role="alert">{failed.text}</p>}
            <div className="acts sheet-acts"><Button isDisabled={!ready || busy} onPress={go}>{words.checkAndConnect}</Button></div>
          </>}
          {busy && <Busy>{words.checking}</Busy>}
          <SheetEnd label={words.other} onPress={other} />
        </>}
      <SheetEnd label={words.close} onPress={() => end(onClose)} />
    </Sheet>
  );
}

/** What is spent without a question, and where the owner is called. */
export type Deal = { project: string; branch: string; spare?: { hours: number; week: number }; pays?: boolean; messenger?: string };
type FirstTaskProps = Window & { tasks: Omit<OpenTask, "queued" | "status">[]; tracker: string; deal: Deal; onStart: (task: { id: string } | { text: string }) => void };
/** The first task: one of the open ones or a new one, then what the agents do without asking, then the start. A task of somebody else is asked about first. */
export function FirstTask({ isOpen, onClose, tasks, tracker, deal, onStart }: FirstTaskProps) {
  const words = useWords().connect;
  const [sure, setSure] = useState<OpenTask>();
  const [chosen, choose] = useState<string>();
  const [text, write] = useState("");
  const isNew = chosen === "new";
  const task = tasks.find((one) => one.id === chosen);
  return (
    <Sheet title={isNew ? words.newTask : task?.title ?? (sure ? words.takeSure(sure.assignee!) : words.firstTask)} text={chosen ? undefined : sure ? words.takeText(sure.title) : tasks.length ? words.openTasks(tracker) : words.noTasks(tracker)} isOpen={isOpen} onClose={onClose} step={`${chosen},${sure?.id}`}>
      {sure ? <div className="acts sheet-acts"><Button onPress={() => { choose(sure.id); setSure(undefined); }}>{words.takeOn}</Button><Button kind="quiet" onPress={() => setSure(undefined)}>{words.takeNo}</Button></div> : !chosen ? <div className="choices">{tasks.map((one) => <Choice key={one.id} label={one.title} detail={`${one.number}, ${ownerOf(one, words)}`} onPress={() => (ofAnother(one) ? setSure({ ...one, queued: false }) : choose(one.id))} />)}<Choice label={words.writeNew} onPress={() => choose("new")} /></div> : <>
        {isNew && <TextField className="field sheet-field" aria-label={words.what} value={text} onChange={write} autoFocus><TextArea rows={4} placeholder={words.what} /></TextField>}
        <div className="deal">
          <h3 className="sheet-part">{words.alone}</h3><ul className="does">{words.aloneList(deal).map((one) => <li key={one}>{one}</li>)}</ul>
          <h3 className="sheet-part">{words.asks}</h3><ul className="does">{words.asksList(deal).map((one) => <li key={one}>{one}</li>)}</ul>
          <p>{deal.messenger ? words.calls(deal.messenger) : words.callsHere}</p>
        </div>
        <div className="acts sheet-acts"><Button isDisabled={isNew && !text.trim()} onPress={() => onStart(isNew ? { text: text.trim() } : { id: chosen })}>{words.start}</Button><Button kind="quiet" onPress={() => choose(undefined)}>{words.otherTask}</Button></div>
      </>}
      <SheetEnd label={words.close} onPress={onClose} />
    </Sheet>
  );
}

type NewTaskProps = Window & { projects: (PickOption & { tracker: string })[]; project: string; onCreate: (task: { text: string; project: string; queue: boolean }) => Sending };
/** A task in the owner's words; what is typed stays when the sheet is closed. */
export function NewTask({ isOpen, onClose, projects, project: at, onCreate }: NewTaskProps) {
  const words = useWords().connect;
  const [project, setProject] = useState(at);
  const [text, write] = useState("");
  const { busy, failed, send } = useSend();
  const create = (queue: boolean) => send(onCreate({ text: text.trim(), project, queue }), () => { write(""); onClose(); });
  return (
    <Sheet title={words.newTask} isOpen={isOpen} onClose={onClose}>
      {projects.length > 1 && <div className="sheet-lines"><Pick label={words.inProject} value={project} options={projects} done={words.done} onChange={setProject} /></div>}
      <TextField className="field sheet-field" aria-label={words.what} value={text} onChange={write} autoFocus><TextArea rows={5} placeholder={words.what} /></TextField>
      <p>{words.newText(projects.find((one) => one.id === project)?.tracker ?? "")}</p>
      {failed && <p className="wrong" role="alert">{failed}</p>}
      <div className="acts sheet-acts"><Button isDisabled={!text.trim() || busy} onPress={() => create(true)}>{words.createQueue}</Button><Button kind="quiet" isDisabled={!text.trim() || busy} onPress={() => create(false)}>{words.create}</Button></div>
      <SheetEnd label={words.close} onPress={onClose} />
    </Sheet>
  );
}

/** `assignee`: `me`, a name, or nobody. */
export type OpenTask = { id: string; number: string; title: string; queued: boolean; assignee?: string; status?: string };
const ofAnother = (task: { assignee?: string }) => !!task.assignee && task.assignee !== "me";
const ownerOf = (task: { assignee?: string }, words: { yours: string; nobodys: string }) => (task.assignee === "me" ? words.yours : task.assignee ?? words.nobodys);
type AddProps = Window & { groups: { title: string; tasks: OpenTask[] }[]; onPut: (id: string, queued: boolean) => void; onNew: () => void };
/** Every open task, chosen by its words and by whose it is, put into the queue one by one. A task of somebody else is asked about first. */
export function AddTasks({ isOpen, onClose, groups, onPut, onNew }: AddProps) {
  const words = useWords().connect;
  const [query, ask] = useState("");
  const [whose, setWhose] = useState("all");
  const [sure, setSure] = useState<OpenTask>();
  const wanted = query.trim().toLowerCase().replace("#", "");
  const fits = (task: OpenTask) => whose === "all" || (whose === "me" ? task.assignee === "me" : whose === "nobody" ? !task.assignee : ofAnother(task));
  const [status, setStatus] = useState("");
  const statuses = [...new Set(groups.flatMap((one) => one.tasks.map((task) => task.status)))].filter((one) => one !== undefined);
  const put = (task: OpenTask) => (!task.queued && ofAnother(task) ? setSure(task) : onPut(task.id, !task.queued));
  const found = groups.map((one) => ({ ...one, tasks: one.tasks.filter((task) => fits(task) && (!status || task.status === status) && `${task.number} ${task.title}`.toLowerCase().includes(wanted)) })).filter((one) => one.tasks.length);
  return (
    <Sheet title={sure ? words.takeSure(sure.assignee!) : words.addTitle} text={sure ? words.takeText(sure.title) : undefined} isOpen={isOpen} onClose={() => { setSure(undefined); onClose(); }} step={sure?.id}>
      {sure ? <div className="acts sheet-acts"><Button onPress={() => { onPut(sure.id, true); setSure(undefined); }}>{words.takeYes}</Button><Button kind="quiet" onPress={() => setSure(undefined)}>{words.takeNo}</Button></div> : <>
      <div className="sheet-field"><Field label={words.find} value={query} onChange={ask} autoComplete="off" /></div>
      <div className="sheet-lines"><Pick label={words.whose2} value={whose} options={words.whoseOptions} done={words.done} onChange={setWhose} />{statuses.length > 1 && <Pick label={words.status} value={status} options={[{ id: "", label: words.anyStatus }, ...statuses.map((one) => ({ id: one, label: one }))]} done={words.done} onChange={setStatus} />}</div>
      <div className="put-list">{found.length ? found.map((one) => <section key={one.title}><h3 className="sheet-part">{one.title}</h3>{one.tasks.map((task) => (
        <div key={task.id} className="put"><span>{task.title}<span className="small">{[task.number, task.status, ownerOf(task, words)].filter(Boolean).join(", ")}</span></span><Plain className="button" data-kind="quiet" aria-pressed={task.queued} aria-label={`${task.queued ? words.queued : words.put}: ${task.title}`} onPress={() => put(task)}>{task.queued ? <><Icon name="ok" />{words.queued}</> : words.put}</Plain></div>
      ))}</section>) : <p>{query || whose !== "all" || status ? words.notFound : words.allQueued}</p>}</div>
      <div className="acts sheet-acts stays"><Button onPress={onClose}>{words.done}</Button><Button kind="quiet" onPress={onNew}>{words.newTask}</Button></div>
      </>}
    </Sheet>
  );
}

type TelegramProps = Window & { phone?: boolean; /** the key of the owner's own bot */ useKey: (key: string) => Promise<Answer>; /** waits for the owner's first message to the bot */ meet: () => Promise<Answer>; onDone: () => void };
/** The owner's own bot: its key, then a first message, by which the bot knows whom to answer. */
export function ConnectTelegram({ isOpen, onClose, phone, useKey, meet, onDone }: TelegramProps) {
  const words = useWords().connect;
  const [key, write] = useState("");
  const [known, setKnown] = useState(false);
  const { busy, failed, step, ask, reset } = useTry();
  const send = () => { if (key.trim() && !busy) ask(useKey(key.trim()), () => { write(""); setKnown(true); }); };
  return (
    <Sheet title={known ? words.writeToBot : words.telegram} text={phone ? words.onComputer : known ? words.writeToBotText : words.telegramText} isOpen={isOpen} onClose={onClose} step={`${known},${step}`}>
      {!phone && (known
        ? <>{failed && <p className="wrong" role="alert">{failed.text}</p>}<div className="acts sheet-acts"><Button isDisabled={busy} onPress={() => ask(meet(), onDone)}>{words.wrote}</Button></div></>
        : <><div className="sheet-field"><Field label={words.botKey} type="password" value={key} onChange={(text) => { write(text); reset(); }} error={failed?.text} autoComplete="off" onEnter={send} /></div><div className="acts sheet-acts"><Button isDisabled={!key.trim() || busy} onPress={send}>{words.further}</Button></div></>)}
      {busy && <Busy>{words.checking}</Busy>}
      <SheetEnd label={words.close} onPress={onClose} />
    </Sheet>
  );
}

/** The code by which another machine joins. */
export const AddMachine = ({ isOpen, onClose, code, minutes, phone }: Window & { code: string; minutes: number; phone?: boolean }) => {
  const words = useWords().connect;
  return <Sheet title={words.machine} text={phone ? words.onComputer : words.machineText} isOpen={isOpen} onClose={onClose}>{!phone && <><p className="code">{code}</p><p>{words.codeText(minutes)}</p></>}<SheetEnd label={words.close} onPress={onClose} /></Sheet>;
};
