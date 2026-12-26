import type { ReactNode } from "react";
import { type Act, Lead } from "../parts/Lead";
import { Line } from "../parts/Line";
import { Merge, type MergeData } from "../parts/Merge";
import { type Draft, Question, type QuestionData } from "../parts/Question";
import { type Remark, Remarks } from "../parts/Remarks";
import { type Step, Steps } from "../parts/Steps";
import { Group } from "../parts/TaskRow";
import { useWords } from "../words";
import { Frame } from "./Frame";

/** What stands first: a question, a merge to decide, or how it goes with what can be done. */
export type Now = { kind: "ask"; question: QuestionData } | { kind: "merge"; merge: MergeData } | { kind: "state"; over: string; live?: boolean; title: string; text?: string; acts?: Act[] };
export type TaskData = {
  title: string; where: string; now: Now; agents: { id: string; name: string; note: string; live?: boolean }[]; remarks: Remark[]; idle: boolean;
  what?: string; steps: Step[]; journal?: string; changes?: { href: string; text: string }; tracker: { name: string; href: string }; canStop: boolean;
};
export type TaskActions = {
  draft: Draft; onDraft: (draft: Draft) => void; onAnswer: (answer: { option?: string; text?: string }) => void; onMerge: () => void; onReturn: (remark: string) => void;
  onAct: (id: string) => void; onRemark: (text: string) => void; onOffer: (id: string, yes: boolean) => void; onStop: () => void; onPause: () => void; onAdd: () => void;
};
type Props = { data: TaskData; waiting: number; notices: number } & TaskActions;

export function Task({ data, waiting, notices, ...on }: Props) {
  const words = useWords();
  const { now } = data;
  const first: Record<Now["kind"], () => ReactNode> = {
    ask: () => now.kind === "ask" && <Question {...now.question} words={words.question} draft={on.draft} onDraft={on.onDraft} onAnswer={on.onAnswer} />,
    merge: () => now.kind === "merge" && <Merge data={now.merge} words={words.merge} onMerge={on.onMerge} onReturn={on.onReturn} />,
    state: () => now.kind === "state" && <Lead {...now} onAct={on.onAct} />,
  };
  return (
    <Frame section="tasks" title={data.title} text={data.where} waiting={waiting} notices={notices} paused={false} back={{ label: words.nav.tasks, href: "#/" }} onPause={on.onPause} onAdd={on.onAdd}>
      {first[now.kind]()}
      {data.agents.length > 0 && <Group title={words.task.agents} count={data.agents.length}>{data.agents.map((one) => <Line key={one.id} label={one.name} detail={one.note} live={one.live} value={words.task.write} href={`#/agent/${one.id}`} />)}</Group>}
      <Remarks remarks={data.remarks} words={{ ...words.remarks, placeholder: data.idle ? words.remarks.idlePlaceholder : words.remarks.placeholder }} hint={data.idle ? words.remarks.idleHint : undefined} onAdd={on.onRemark} onOffer={on.onOffer} />
      {data.what && <Group title={words.task.what}><p className="what">{data.what}</p></Group>}
      {data.steps.length > 0 && <Group title={words.task.plan}><Steps steps={data.steps} /></Group>}
      <Group title={words.task.actions}>
        {data.journal && <Line label={words.task.journal} detail={words.task.journalText} href={data.journal} />}
        {data.changes && <Line label={words.merge.changes} detail={data.changes.text} href={data.changes.href} outside />}
        <Line label={words.task.open(data.tracker.name)} href={data.tracker.href} outside />
        {data.canStop && <Line label={words.task.stop} detail={words.task.stopText} danger onPress={on.onStop} />}
      </Group>
    </Frame>
  );
}
