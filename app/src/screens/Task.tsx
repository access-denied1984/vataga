import { type ReactNode, useEffect, useRef, useState } from "react";
import { Button as Plain } from "react-aria-components";
import { Button } from "../parts/Button";
import { type Act, Lead } from "../parts/Lead";
import { Line } from "../parts/Line";
import { Merge, type MergeData } from "../parts/Merge";
import { type Draft, Question, type QuestionData } from "../parts/Question";
import { type Remark, Remarks } from "../parts/Remarks";
import { Choice, Sheet } from "../parts/Sheet";
import type { Sending } from "../parts/useSend";
import { type Step, Steps } from "../parts/Steps";
import { Group, type Task as Row, TaskRow } from "../parts/TaskRow";
import { useWords } from "../words";
import { Frame } from "./Frame";

/** What stands first: a question, a merge to decide, or how it goes with what can be done. */
export type Now = { kind: "ask"; question: QuestionData } | { kind: "merge"; merge: MergeData } | { kind: "state"; over: string; live?: boolean; title: string; text?: string; /** what an agent wrote for the owner to publish */ quotes?: string[]; acts?: Act[] };
export type TaskData = {
  title: string; where: string; now: Now; agents: { id: string; name: string; note: string; live?: boolean }[]; /** none: nothing can be added to it, as to a mention */ remarks?: Remark[]; idle: boolean; /** the tasks of an epic */ tasks?: Row[];
  what?: string; steps: Step[]; journal?: string; changes?: { href: string; text: string }; tracker?: { name: string; href: string }; canStop: boolean; /** it goes by the steps the project had when it began */ oldSteps?: boolean;
};
export type TaskActions = {
  draft: Draft; onDraft: (draft: Draft) => void; onAnswer: (answer: { option?: string; text?: string }) => void; onMerge: () => void; onReturn: (remark: string) => void;
  /** an act of `now`; `restart` is asked about here and comes as `onRestart` */ onAct: (id: string) => void; onRestart: (keepBranch: boolean) => void; onRemark: (text: string) => Sending; onOffer: (id: string, yes: boolean) => void; onStop: () => void; onNewSteps?: () => void; onPause: () => void; onAdd: () => void;
};
type Props = { data: TaskData; waiting: number; notices: number; offlineSince?: string } & TaskActions;

export function Task({ data, waiting, notices, offlineSince, ...on }: Props) {
  const words = useWords();
  const { now } = data;
  const [asks, ask] = useState<"stop" | "restart" | "steps" | null>(null);
  const place = useRef<HTMLDivElement>(null);
  const acted = useRef(false);
  const title = now.kind === "ask" ? now.question.title : now.kind === "merge" ? words.merge.title(now.merge.branch) : now.title;
  const [said, say] = useState("");

  // the owner pressed a button and the card is another one: the focus goes to its first action, else to its title, and the title is read out
  useEffect(() => {
    if (!acted.current) return;
    acted.current = false;
    say(title);
    const next = place.current?.querySelector<HTMLElement>(".acts .button:not([data-disabled])") ?? place.current?.querySelector<HTMLElement>("h2");
    const wait = setTimeout(() => next?.focus());
    return () => clearTimeout(wait);
  }, [now.kind, title]);
  const act = <T extends unknown[]>(what: (...given: T) => void) => (...given: T) => { acted.current = true; what(...given); };
  const close = (what: () => void) => { ask(null); act(what)(); };
  const first: Record<Now["kind"], () => ReactNode> = {
    ask: () => now.kind === "ask" && <Question {...now.question} words={words.question} draft={on.draft} onDraft={on.onDraft} onAnswer={act(on.onAnswer)} />,
    merge: () => now.kind === "merge" && <Merge data={now.merge} words={words.merge} onMerge={act(on.onMerge)} onReturn={act(on.onReturn)} />,
    state: () => now.kind === "state" && <Lead {...now} onAct={(id) => (id === "restart" ? ask("restart") : act(on.onAct)(id))}>{now.quotes && <div className="quotes">{now.quotes.map((one) => <p key={one}>{one}</p>)}</div>}</Lead>,
  };
  return (
    <Frame section="tasks" title={data.title} text={data.where} waiting={waiting} notices={notices} offlineSince={offlineSince} paused={false} back={{ label: words.nav.tasks, href: "#/" }} onPause={on.onPause} onAdd={on.onAdd}>
      <div ref={place}>{first[now.kind]()}</div>
      <p className="unseen" role="status">{said}</p>
      {data.agents.length > 0 && <Group title={words.task.agents} count={data.agents.length}>{data.agents.map((one) => <Line key={one.id} label={one.name} detail={one.note} live={one.live} value={words.task.write} href={`#/agent/${one.id}`} />)}</Group>}
      {data.tasks && <Group title={words.task.parts} count={data.tasks.length}>{data.tasks.map((one) => <TaskRow key={one.id} task={one} />)}</Group>}
      {data.remarks && <Remarks remarks={data.remarks} words={{ ...words.remarks, placeholder: data.idle ? words.remarks.idlePlaceholder : words.remarks.placeholder }} hint={data.idle ? words.remarks.idleHint : undefined} onAdd={on.onRemark} onOffer={(id, yes) => (yes ? act(on.onOffer)(id, yes) : on.onOffer(id, yes))} />}
      {data.what && <Group title={words.task.what}><p className="what">{data.what}</p></Group>}
      {data.steps.length > 0 && <Group title={words.task.plan}><Steps steps={data.steps} /></Group>}
      {(data.journal || data.changes || data.tracker || data.canStop || data.oldSteps) && <Group title={words.task.actions}>
        {data.journal && <Line label={words.task.journal} detail={words.task.journalText} href={data.journal} />}
        {data.changes && <Line label={words.merge.changes} detail={data.changes.text} href={data.changes.href} outside />}
        {data.tracker && <Line label={words.task.open(data.tracker.name)} href={data.tracker.href} outside />}
        {data.oldSteps && <Line label={words.task.newSteps} detail={words.task.newStepsText} onPress={() => ask("steps")} />}
        {data.canStop && <Line label={words.task.stop} detail={words.task.stopText} danger onPress={() => ask("stop")} />}
      </Group>}
      <Sheet title={words.task.stopSure} text={words.task.stopText} isOpen={asks === "stop"} onClose={() => ask(null)}>
        <div className="acts sheet-acts"><Button kind="danger" onPress={() => close(on.onStop)}>{words.task.stopYes}</Button><Button kind="quiet" onPress={() => ask(null)}>{words.task.keep}</Button></div>
      </Sheet>
      <Sheet title={words.task.newStepsSure} text={words.task.newStepsWhat} isOpen={asks === "steps"} onClose={() => ask(null)}>
        <div className="acts sheet-acts"><Button onPress={() => close(() => on.onNewSteps?.())}>{words.task.newStepsYes}</Button><Button kind="quiet" onPress={() => ask(null)}>{words.form.keep}</Button></div>
      </Sheet>
      <Sheet title={words.task.restart} text={words.task.restartText} isOpen={asks === "restart"} onClose={() => ask(null)}>
        <Choice label={words.task.old} detail={words.task.oldText} onPress={() => close(() => on.onRestart(true))} />
        <Choice label={words.task.fresh} detail={words.task.freshText} onPress={() => close(() => on.onRestart(false))} />
        <Plain className="plain-button" onPress={() => ask(null)}>{words.task.cancel}</Plain>
      </Sheet>
    </Frame>
  );
}
