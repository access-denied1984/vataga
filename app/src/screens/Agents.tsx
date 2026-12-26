import { useEffect, useRef, useState } from "react";
import { Button as Plain, Link, TextArea, TextField } from "react-aria-components";
import { Button } from "../parts/Button";
import { Field } from "../parts/Field";
import { Icon } from "../parts/Icon";
import { Lead } from "../parts/Lead";
import { type Limit, Limits } from "../parts/Limits";
import { Line } from "../parts/Line";
import { Options, Pick, type PickOption, SheetEnd } from "../parts/Pick";
import { Sheet } from "../parts/Sheet";
import { Sortable } from "../parts/Sortable";
import { Stepper } from "../parts/Stepper";
import { Switch } from "../parts/Switch";
import { Group } from "../parts/TaskRow";
import { type Sending, useSend } from "../parts/useSend";
import { Undo } from "../parts/Undo";
import { useWords } from "../words";
import { Frame } from "./Frame";

/** What the frame of every screen needs to know of the rest of the app. */
export type Around = { waiting: number; notices: number; paused: boolean; /** the engine does not answer: what is shown is of that time */ offlineSince?: string; onPause: () => void; onAdd: () => void };

export type AgentsData = { working: { id: string; task: string; now: string }[]; parallel: number; note?: { text: string; bad?: boolean } };
export function Agents({ data, around, onParallel }: { data: AgentsData; around: Around; onParallel: (count: number) => void }) {
  const words = useWords().agents;
  return (
    <Frame section="agents" low title={words.title} text={data.working.length ? words.working(data.working.length, data.parallel) : words.nobody} {...around}>
      <Group title={words.now} count={data.working.length}>
        {data.working.length ? data.working.map((one) => <Line key={one.id} label={one.task} detail={one.now} live href={`#/agent/${one.id}`} value={words.write} />) : <p className="empty">{words.nobodyText}</p>}
        <Stepper label={words.parallel} detail={words.parallelText} less={words.fewer} more={words.more} value={data.parallel} max={20} onChange={onParallel} />
      </Group>
      <Group title={words.setUp}>
        <Line label={words.roles} detail={words.rolesText} href="#/agents/roles" />
        <Line label={words.models} detail={data.note ? <span data-bad={data.note.bad || undefined}>{data.note.text}</span> : words.enough} href="#/agents/models" />
      </Group>
    </Frame>
  );
}

export type Said = { id: string; by?: string; text: string; state?: string; /** what can be made of the owner's words */ turn?: { label: string } | { done: string } };
export type AgentData = { name: string; task: string; taskHref: string; waits?: string; now?: string; result?: { title: string; text: string }; talk: Said[]; steps: { id: string; title: string; detail?: string }[]; role: string; roleHref: string };
export function Agent({ data, around, onSay, onTurn, onStop }: { data: AgentData; around: Around; onSay: (text: string) => Sending; onTurn: (id: string) => void; onStop: () => void }) {
  const all = useWords();
  const words = all.agent;
  const [text, write] = useState("");
  const [stops, setStops] = useState(false);
  const { busy, failed, send } = useSend();
  const field = useRef<HTMLTextAreaElement>(null);
  const turned = useRef<HTMLElement | null>(null);
  useEffect(() => { turned.current?.querySelector<HTMLElement>("[data-done]")?.focus(); turned.current = null; }, [data.talk]);
  return (
    <Frame section="tasks" low title={data.name} text={data.task} back={{ label: words.back, href: data.taskHref }} {...around}>
      {data.waits && <Link className="service waits" href={data.taskHref}>{data.waits}<Icon name="right" /></Link>}
      {data.now && <Group title={words.now}><p className="what"><span className="over" data-live>{data.now}</span></p></Group>}
      {data.result && <Group title={words.result}><p className="what"><b>{data.result.title}</b>{"\n"}{data.result.text}</p></Group>}
      <Group title={words.talk}>
        {data.talk.length > 0 && <ul className="remarks">{data.talk.map((one) => (
          <li key={one.id}><span className="small">{one.by ?? words.you}{one.state && `, ${one.state}`}</span><p>{one.text}</p>
            {one.turn && ("label" in one.turn ? <Plain className="text-button" onPress={(event) => { turned.current = event.target.closest("li"); onTurn(one.id); }}>{one.turn.label}</Plain> : <span className="small" data-done tabIndex={-1}>{one.turn.done}</span>)}</li>
        ))}</ul>}
        <div className="compose">
          <TextField className="field" aria-label={words.label} value={text} onChange={write}><TextArea ref={field} rows={2} placeholder={words.placeholder} /></TextField>
          {failed && <p className="wrong" role="alert">{failed}</p>}<div className="compose-foot"><span className="small">{words.hint}</span><Button kind="quiet" isDisabled={!text.trim() || busy} onPress={() => { send(onSay(text.trim()), () => write("")); field.current?.focus(); }}>{words.send}</Button></div>
        </div>
      </Group>
      <Group title={data.now ? words.steps : words.did}>
        {data.steps.length ? <ol className="did">{data.steps.map((one, at) => <li key={one.id} data-now={(data.now && at === data.steps.length - 1) || undefined}>{one.title}{one.detail && <span className="small">{one.detail}</span>}</li>)}</ol> : <p className="empty">{words.noSteps}</p>}
      </Group>
      <Group title={all.task.actions}>
        <Line label={words.role(data.role)} detail={words.roleText} href={data.roleHref} />
        {data.now && <Line label={all.task.stop} detail={all.task.stopText} danger onPress={() => setStops(true)} />}
      </Group>
      <Sheet title={all.task.stopSure} text={all.task.stopText} isOpen={stops} onClose={() => setStops(false)}>
        <div className="acts sheet-acts"><Button kind="danger" onPress={() => { setStops(false); onStop(); }}>{all.task.stopYes}</Button><Button kind="quiet" onPress={() => setStops(false)}>{all.task.keep}</Button></div>
      </Sheet>
    </Frame>
  );
}

export function Roles({ roles, around }: { roles: { id: string; name: string; text: string; models: string }[]; around: Around }) {
  const words = useWords().roles;
  return (
    <Frame section="agents" low title={words.title} text={words.text} back={{ label: words.back, href: "#/agents" }} {...around}>
      <section className="group">{roles.map((one) => <Line key={one.id} label={one.name} detail={<>{one.text}<span className="strong">{one.models}</span></>} href={`#/agents/role/${one.id}`} />)}</section>
    </Frame>
  );
}

/** `id` is that of the offer it was made of. */
export type RoleModel = { id: string; title: string; from: string; fromHref: string; left: string; when: string; next?: boolean };
/** `offers`: each pair of a model and where it comes from; one that is in the role already, or is too weak for it, is off. */
export type RoleData = {
  name: string; text: string; does: string[]; own: string; skills: { id: string; name: string; on: boolean }[]; instruction: string; models: RoleModel[]; first: "left" | "list";
  offers: PickOption[]; conditions: PickOption[]; effort: "less" | "usual" | "more"; tries: number; /** a phone may read this, not change it */ onlyRead?: boolean;
};
export type RoleActions = {
  onOwn: (text: string) => void; onSkill: (id: string, on: boolean) => void; onFirst: (first: "left" | "list") => void; onOrder: (ids: string[]) => void; onWhen: (id: string, when: string) => void;
  onAddModel: (offer: string) => void; onReplaceModel: (id: string, offer: string) => void; onRemoveModel: (id: string) => void; onReturnModel: (model: RoleModel, at: number) => void; onEffort: (effort: RoleData["effort"]) => void; onTries: (tries: number) => void;
};
export function Role({ data, around, ...on }: { data: RoleData; around: Around } & RoleActions) {
  const words = useWords().role;
  const [open, setOpen] = useState<"own" | "skills" | "instruction" | "add" | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [own, write] = useState(data.own);
  const [offer, setOffer] = useState<string>();
  const [replaces, setReplaces] = useState<string | null>(null);
  const [removed, setRemoved] = useState<{ model: RoleModel; at: number } | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const goTo = (at: number) => setTimeout(() => { const rows = list.current?.querySelectorAll<HTMLElement>("[data-model] .line, .open"); if (rows && (!document.activeElement || document.activeElement === document.body)) rows[Math.min(at, rows.length - 1)]?.focus(); }, 80);   // after the sheet is gone
  const shut = () => { if (model) goTo(data.models.findIndex((one) => one.id === model)); setOpen(null); setModel(null); setOffer(undefined); setReplaces(null); };
  // a new model is shown at once: when it is taken is the next thing to say
  const add = () => { if (replaces) on.onReplaceModel(replaces, offer!); else on.onAddModel(offer!); shut(); setModel(offer!); };
  const remove = (id: string) => {
    const at = data.models.findIndex((one) => one.id === id);
    setRemoved({ model: data.models[at], at });
    on.onRemoveModel(id);
    shut();
    goTo(at);
  };
  const shown = data.models.find((one) => one.id === model);
  const about = (one: RoleModel) => <>{one.from}, {one.left}<span className="strong">{data.conditions.find((when) => when.id === one.when)?.label}{one.next && <>. <span data-status="run">{words.next}</span></>}</span></>;
  const mine = data.first === "list" && data.models.length > 1;
  return (
    <Frame section="agents" low title={data.name} text={data.text} back={{ label: words.back, href: "#/agents/roles" }} {...around}>
      <Group title={words.does}>
        <ul className="does">{data.does.map((one) => <li key={one}>{one}</li>)}</ul>
        <Line label={words.own} detail={data.own ? <span className="mine">{data.own}</span> : words.ownText} opens onPress={() => setOpen("own")} />
        <Line label={words.skills} detail={data.skills.filter((one) => one.on).map((one) => one.name).join(", ") || words.none} opens onPress={() => setOpen("skills")} />
        <Line label={words.instruction} detail={words.instructionText} opens onPress={() => setOpen("instruction")} />
      </Group>
      <Group title={words.models}>
        <div ref={list}>{mine
          ? <Sortable items={data.models.map((one) => ({ ...one, spoken: `${one.title}, ${one.from}` }))} keepsOne words={words.sort} onOrder={on.onOrder} onRemove={remove} render={(one, place) => <button type="button" className="open" onClick={() => setModel(one.id)}><span className="place">{place}</span><span className="line-words">{one.title}<span className="small">{about(one)}</span></span></button>} />
          : data.models.map((one) => <div key={one.id} data-model><Line label={one.title} detail={about(one)} opens onPress={() => setModel(one.id)} /></div>)}</div>
        {!data.models.some((one) => one.next) && <p className="empty">{words.nobody}</p>}
        {data.models.length > 1 && <Pick label={words.first} value={data.first} options={[{ id: "left", label: words.firstLeft, detail: words.firstLeftText }, { id: "list", label: words.firstList, detail: words.firstListText }]} done={words.done} onChange={(id) => on.onFirst(id as "left" | "list")} />}
        <div className="queue-foot"><Plain className="plain-button" onPress={() => setOpen("add")}><Icon name="plus" />{words.add}</Plain></div>
      </Group>
      <Group title={words.hard}>
        <Pick label={words.effort} value={data.effort} options={words.efforts} done={words.done} onChange={(id) => on.onEffort(id as RoleData["effort"])} />
        <Stepper label={words.tries} detail={words.triesText} less={words.fewer} more={words.more} value={data.tries} max={20} onChange={on.onTries} />
      </Group>

      {removed && <Undo key={removed.model.id} text={words.removed} action={words.putBack} onUndo={() => { on.onReturnModel(removed.model, removed.at); setRemoved(null); goTo(removed.at); }} onGone={() => setRemoved(null)} />}
      <Sheet title={words.own} text={data.onlyRead ? words.onComputer : words.ownHint} isOpen={open === "own"} onClose={shut}>
        {data.onlyRead ? <p className="mine">{data.own}</p> : <><TextField className="field sheet-field" aria-label={words.own} value={own} onChange={write}><TextArea rows={6} placeholder={words.ownExample} /></TextField><div className="acts sheet-acts"><Button onPress={() => { on.onOwn(own.trim()); shut(); }}>{words.save}</Button></div></>}
        <SheetEnd label={words.close} onPress={shut} />
      </Sheet>
      <Sheet title={words.skills} text={words.skillsText} isOpen={open === "skills"} onClose={shut}>
        <div className="sheet-list">{data.skills.map((one) => <Switch key={one.id} label={one.name} isSelected={one.on} onChange={(is) => on.onSkill(one.id, is)} />)}</div><SheetEnd label={words.done} onPress={shut} />
      </Sheet>
      <Sheet title={words.instruction} text={words.instructionHint} isOpen={open === "instruction"} onClose={shut}><pre className="instruction" lang="en" tabIndex={0}>{data.instruction}</pre><SheetEnd label={words.close} onPress={shut} /></Sheet>
      <Sheet title={replaces ? words.replace : words.add} text={replaces ? undefined : words.addText} isOpen={open === "add"} onClose={shut}><Options label={words.add} options={data.offers} value={offer} onChange={setOffer} /><div className="acts sheet-acts stays"><Button isDisabled={!offer} onPress={add}>{replaces ? words.replaceYes : words.addYes}</Button></div><SheetEnd label={words.close} onPress={shut} /></Sheet>
      <Sheet title={shown?.title ?? ""} text={shown && `${shown.from}, ${shown.left}`} isOpen={!!shown} onClose={shut}>
        <h3 className="sheet-part">{words.when}</h3>
        <Options label={words.when} options={data.conditions} value={shown?.when} onChange={(when) => shown && on.onWhen(shown.id, when)} />
        <div className="sheet-lines">
          <Line label={words.replace} opens onPress={() => { setReplaces(model); setModel(null); setOpen("add"); }} />
          {shown && <Line label={words.source} detail={shown.from} href={shown.fromHref} />}
          {shown && data.models.length > 1 && <Line label={words.remove} danger onPress={() => remove(shown.id)} />}
        </div>
        <SheetEnd label={words.done} onPress={shut} />
      </Sheet>
    </Frame>
  );
}

export type Source = { id: string; name: string; note: string; bad?: boolean; limits: Limit[] };
export function Models({ sources, around, onConnect }: { sources: Source[]; around: Around; onConnect: () => void }) {
  const words = useWords().models;
  return (
    <Frame section="agents" low title={words.title} text={words.text} back={{ label: words.back, href: "#/agents" }} {...around}>
      <Group title={words.connected}>
        {sources.map((one) => <Link key={one.id} className="line source" href={`#/agents/model/${one.id}`}><span className="line-words"><b>{one.name}</b><span className="small" data-status={one.bad ? "failed" : undefined}>{one.note}</span></span>{one.limits.length > 0 && <Limits limits={one.limits} />}<Icon name="right" /></Link>)}
        <div className="queue-foot"><Plain className="plain-button" onPress={onConnect}><Icon name="plus" />{words.connect}</Plain></div>
      </Group>
    </Frame>
  );
}

export type SourceData = Source & { kind: string; resets?: string; spare?: { hours: number; week: number }; pause: string; pauses: PickOption[]; roles: { id: string; name: string; models: string }[]; offers: string[]; canSignIn: boolean; /** closed after a refusal of the service */ held?: string; /** agents that work on a local model now */ runs?: number };
type SourceActions = { onSpare: (spare: { hours: number; week: number }) => void; onPause: (pause: string) => void; onSignIn: () => void; onWithout: () => void; onDisconnect: () => void; onOffer: (name: string) => void; onRelease?: () => void; onStopRuns?: () => void };
export function Model({ data, around, ...on }: { data: SourceData; around: Around } & SourceActions) {
  const words = useWords().models;
  const [leaves, setLeaves] = useState(false);
  const [adds, setAdds] = useState(false);
  const [stops, setStops] = useState(false);
  const [name, write] = useState("");
  const { spare } = data;
  return (
    <Frame section="agents" low title={data.name} text={data.kind} back={{ label: words.title, href: "#/agents/models" }} {...around}>
      {data.bad && <Lead over={data.note} title={words.unread} text={words.unreadText} acts={[{ id: "in", label: words.signIn }, { id: "without", label: words.without, kind: "quiet" }]} onAct={(id) => (id === "in" ? on.onSignIn() : on.onWithout())} />}
      {data.held && !data.bad && <Lead over={words.held} title={data.held} acts={[{ id: "open", label: words.release }]} onAct={() => on.onRelease?.()} />}
      {data.limits.length > 0 && <Group title={words.left}><div className="what"><Limits limits={data.limits} /><p className="small">{data.resets}</p></div></Group>}
      {spare && <Group title={words.spare}>
        <Stepper label={words.spareHours} unit="%" step={5} min={0} max={90} less={words.less} more={words.more} value={spare.hours} onChange={(hours) => on.onSpare({ ...spare, hours })} />
        <Stepper label={words.spareWeek} unit="%" step={5} min={0} max={90} less={words.less} more={words.more} value={spare.week} onChange={(week) => on.onSpare({ ...spare, week })} />
        <p className="empty">{words.spareText}</p>
      </Group>}
      <Group title={words.work}><Pick label={words.pause} value={data.pause} options={data.pauses} done={words.done} onChange={on.onPause} /></Group>
      <Group title={words.roles}>{data.roles.length ? data.roles.map((one) => <Line key={one.id} label={one.name} value={<span className="line-pick">{one.models}</span>} href={`#/agents/role/${one.id}`} />) : <p className="empty">{words.noRoles}</p>}</Group>
      <Group title={words.offers}><ul className="does">{data.offers.map((one) => <li key={one}>{one}</li>)}</ul>
        <div className="queue-foot"><Plain className="plain-button" onPress={() => { write(""); setAdds(true); }}><Icon name="plus" />{words.addOffer}</Plain></div>
      </Group>
      <Group title={words.actions}>
        {data.canSignIn && !data.bad && <Line label={words.signIn} detail={words.signInText} onPress={on.onSignIn} />}
        {!!data.runs && <Line label={words.stopRuns} detail={words.stopRunsText(data.runs)} danger onPress={() => setStops(true)} />}
        <Line label={words.disconnect} danger onPress={() => setLeaves(true)} />
      </Group>
      <Sheet title={words.addOffer} text={words.addOfferText} isOpen={adds} onClose={() => setAdds(false)}>
        <div className="sheet-field"><Field label={words.offerName} value={name} onChange={write} /></div>
        <div className="acts sheet-acts"><Button isDisabled={!name.trim()} onPress={() => { on.onOffer(name.trim()); setAdds(false); }}>{words.add}</Button></div>
        <SheetEnd label={words.done} onPress={() => setAdds(false)} />
      </Sheet>
      <Sheet title={words.stopRunsSure} text={words.stopRunsText(data.runs ?? 0)} isOpen={stops} onClose={() => setStops(false)}>
        <div className="acts sheet-acts"><Button kind="danger" onPress={() => { setStops(false); on.onStopRuns?.(); }}>{words.stopRunsYes}</Button><Button kind="quiet" onPress={() => setStops(false)}>{words.stopRunsNo}</Button></div>
      </Sheet>
      <Sheet title={words.disconnectSure(data.name)} text={words.disconnectText(data.roles.length)} isOpen={leaves} onClose={() => setLeaves(false)}>
        <div className="acts sheet-acts"><Button kind="danger" onPress={() => { setLeaves(false); on.onDisconnect(); }}>{words.disconnect}</Button><Button kind="quiet" onPress={() => setLeaves(false)}>{words.keep}</Button></div>
      </Sheet>
    </Frame>
  );
}
