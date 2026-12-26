import { useState } from "react";
import { Button } from "./Button";
import { Field } from "./Field";
import { Line } from "./Line";
import { Pick, type PickOption, SheetEnd } from "./Pick";
import { Sheet } from "./Sheet";
import { Stepper } from "./Stepper";
import { Switch } from "./Switch";
import { answered, type Sending, useSend } from "./useSend";
import { Group } from "./TaskRow";

type Base = { id: string; label: string; detail?: string; /** shown, but not changed from here: why */ locked?: string };
export type Row = Base & (
  | { kind: "pick"; options: PickOption[] } | { kind: "switch" } | { kind: "number"; min?: number; max?: number; unit?: string } | { kind: "text"; hint?: string; /** what may be saved, and what is said of the rest */ allowed?: { pattern: RegExp; wrong: string } } | { kind: "hours"; from: string; to: string }
  | { kind: "several"; options: PickOption[] } | { kind: "link"; href: string; value?: string } | { kind: "act"; danger?: boolean; /** asked before it is done */ sure?: string; yes?: string } | { kind: "fact"; value: string }
);
export type Section = { title: string; hint?: string; rows: Row[] };
export type Value = string | number | boolean | string[];
export type FormWords = { done: string; save: string; close: string; less: string; more: string; none: string; keep: string; busy: string; saved: string; putBack: string; noAnswer: string };
/** What came of an act; it stands in the row. */
export type Outcome = { text: string; bad?: boolean };
type Props = { sections: Section[]; values: Record<string, Value>; words: FormWords; onChange: (id: string, value: Value) => Sending; /** an answer is shown in the row that was pressed */ onAct: (id: string) => void | Promise<Outcome> };

/** Settings as rows: each is changed where it stands or in a sheet. What a row is comes from the data, so a new setting needs no new part. */
export const Form = ({ sections, ...rest }: Props) => <>{sections.map((one) => {
  const locked = one.rows.find((row) => row.locked)?.locked;   // said once under the rows, not in each
  return <Group key={one.title} title={one.title}>{one.rows.map((row) => <FormRow key={row.id} row={row} {...rest} />)}{(one.hint || locked) && <p className="hint">{[one.hint, locked].filter(Boolean).join(" ")}</p>}</Group>;
})}</>;

function FormRow({ row, values, words, onChange: put, onAct }: { row: Row } & Omit<Props, "sections">) {
  const [open, setOpen] = useState(false);
  const { busy, failed, send, forget } = useSend();
  const onChange = (id: string, next: Value, done?: () => void) => send(put(id, next), done);
  const wrongs = failed && <p className="wrong" role="alert">{failed}</p>;   // in the open sheet
  const wrongRow = failed && !open && <p className="wrong in-row" role="alert">{failed}</p>;
  const [text, write] = useState("");
  const [till, writeTill] = useState("");
  const [came, setCame] = useState<Outcome | "busy">();
  const act = () => { const answer = onAct(row.id); if (answer) { setCame("busy"); answered(answer, words.noAnswer).then((one) => setCame("ok" in one ? { text: one.text, bad: true } : one)); } };
  const value = values[row.id];
  const { label, detail } = row;
  const shut = () => { setOpen(false); forget(); };
  const named = (options: PickOption[]) => options.filter((one) => (Array.isArray(value) ? value.includes(one.id) : value === one.id)).map((one) => one.label).join(", ");
  if (row.locked) {
    const shown = row.kind === "pick" || row.kind === "several" ? named(row.options) : row.kind === "switch" || row.kind === "act" ? undefined : `${value ?? ""}${row.kind === "number" && row.unit ? ` ${row.unit}` : ""}`;
    if (row.kind === "switch") return <div className="form-switch"><Switch label={label} hint={detail} isSelected={!!value} isDisabled /></div>;
    return <div className="line fact"><span className="line-words">{label}{row.kind === "several" && <span className="small">{shown}</span>}</span>{row.kind !== "several" && <span className="line-pick">{shown}</span>}</div>;
  }
  switch (row.kind) {
    case "pick": return <Pick label={label} detail={detail} options={row.options} value={String(value)} done={words.done} failed={failed} onChange={(id) => onChange(row.id, id)} />;
    case "switch": return <div className="form-switch"><Switch label={label} hint={detail} isSelected={!!value} onChange={(on) => onChange(row.id, on)} />{wrongRow}</div>;
    case "number": return <><Stepper label={label} detail={detail ?? ""} unit={row.unit} less={words.less} more={words.more} min={row.min} max={row.max} value={Number(value)} onChange={(next) => onChange(row.id, next)} />{wrongRow}</>;
    case "link": return <Line label={label} detail={detail} href={row.href} value={row.value && <span className="line-pick">{row.value}</span>} />;
    case "fact": return <div className="line fact"><span className="line-words">{label}{detail && <span className="small">{detail}</span>}</span><span className="line-pick">{row.value}</span></div>;
    case "text": {
      const wrong = text.trim() && row.allowed && !row.allowed.pattern.test(text.trim()) ? row.allowed.wrong : undefined;
      const save = () => { if (text.trim() && !wrong) onChange(row.id, text.trim(), shut); };
      return (
        <>
          <Line label={label} detail={detail} opens value={<span className="line-pick">{String(value)}</span>} onPress={() => { write(String(value)); setOpen(true); }} />
          <Sheet title={label} text={row.hint} isOpen={open} onClose={shut}>
            <div className="sheet-field"><Field label={label} value={text} onChange={write} error={wrong ?? failed} onEnter={save} /></div>
            <div className="acts sheet-acts"><Button isDisabled={!text.trim() || !!wrong || busy} onPress={save}>{words.save}</Button></div><SheetEnd label={words.close} onPress={shut} />
          </Sheet>
        </>
      );
    }
    case "hours": {
      const save = () => { if (text && till) onChange(row.id, `${text} – ${till}`, shut); };
      return (
        <>
          <Line label={label} detail={detail} opens value={<span className="line-pick">{String(value)}</span>} onPress={() => { const [from, to] = String(value).split(" – "); write(from); writeTill(to); setOpen(true); }} />
          <Sheet title={label} isOpen={open} onClose={shut}>
            <div className="sheet-field two"><Field label={row.from} type="time" value={text} onChange={write} onEnter={save} /><Field label={row.to} type="time" value={till} onChange={writeTill} onEnter={save} /></div>{wrongs}
            <div className="acts sheet-acts"><Button isDisabled={!text || !till || busy} onPress={save}>{words.save}</Button></div><SheetEnd label={words.close} onPress={shut} />
          </Sheet>
        </>
      );
    }
    case "several": return (
      <>
        <Line label={label} detail={named(row.options) || words.none} opens onPress={() => setOpen(true)} />
        <Sheet title={label} text={detail} isOpen={open} onClose={shut}>
          <div className="sheet-list">{row.options.map((one) => { const on = (value as string[]).includes(one.id); return <Switch key={one.id} label={one.label} hint={one.detail} isSelected={on} onChange={() => onChange(row.id, on ? (value as string[]).filter((id) => id !== one.id) : [...(value as string[]), one.id])} />; })}</div>{wrongs}<SheetEnd label={words.done} onPress={shut} />
        </Sheet>
      </>
    );
    case "act": return (
      <>
        <Line label={label} detail={came ? <span role="status" className="came" data-bad={(came !== "busy" && came.bad) || undefined}>{came === "busy" ? words.busy : came.text}</span> : detail} danger={row.danger} onPress={() => (row.sure ? setOpen(true) : act())} />
        {row.sure && <Sheet title={row.sure} text={detail} isOpen={open} onClose={shut}><div className="acts sheet-acts"><Button kind="danger" onPress={() => { shut(); act(); }}>{row.yes ?? label}</Button><Button kind="quiet" onPress={shut}>{words.keep}</Button></div></Sheet>}
      </>
    );
  }
}
