import { useRef, useState } from "react";
import { TextArea, TextField } from "react-aria-components";
import { Button } from "./Button";
import { type Sending, useSend } from "./useSend";

/** `offer`: the agent asks whether to take the change on; nothing begins before the owner's yes. */
export type Remark = { id: string; text: string; state: string; answer?: { by: string; text: string; offer?: boolean } };
export type RemarkWords = { title: string; label: string; placeholder: string; add: string; yes: string; no: string };
type Props = { remarks: Remark[]; words: RemarkWords; hint?: string; onAdd: (text: string) => Sending; onOffer: (id: string, yes: boolean) => void };

/** What the owner adds to a task, who has read it, and what was answered. */
export function Remarks({ remarks, words, hint, onAdd, onOffer }: Props) {
  const [text, write] = useState("");
  const { busy, failed, send } = useSend();
  const field = useRef<HTMLTextAreaElement>(null);   // the pressed button is off or gone afterwards, so the focus goes here
  return (
    <section className="group">
      <h2><span className="heading">{words.title} {remarks.length > 0 && <b>{remarks.length}</b>}</span></h2>
      {remarks.length > 0 && <ul className="remarks">{remarks.map((one) => (
        <li key={one.id}>
          <p>{one.text}</p><span className="small">{one.state}</span>
          {one.answer && <div className="reply"><span className="small">{one.answer.by}</span><p>{one.answer.text}</p>
            {one.answer.offer && <div className="acts"><Button kind="need" onPress={() => onOffer(one.id, true)}>{words.yes}</Button><Button kind="quiet" onPress={() => { onOffer(one.id, false); field.current?.focus(); }}>{words.no}</Button></div>}</div>}
        </li>
      ))}</ul>}
      <div className="compose">
        <TextField className="field" aria-label={words.label} value={text} onChange={write}><TextArea ref={field} rows={2} placeholder={words.placeholder} /></TextField>
        {failed && <p className="wrong" role="alert">{failed}</p>}<div className="compose-foot"><span className="small">{hint}</span><Button kind="quiet" isDisabled={!text.trim() || busy} onPress={() => { send(onAdd(text.trim()), () => write("")); field.current?.focus(); }}>{words.add}</Button></div>
      </div>
    </section>
  );
}
