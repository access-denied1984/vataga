import { useRef } from "react";
import { Button as Plain, Disclosure, DisclosurePanel, Label, Link, Radio, RadioGroup, TextArea, TextField } from "react-aria-components";
import { Button } from "./Button";
import { Lead } from "./Lead";

export type Option = { id: string; label: string; detail?: string; advised?: boolean };
export type Draft = { option?: string; text: string };
export type QuestionWords = { answer: string; choose: string; own: string; ownPlaceholder: string; advised: string; ask: string };
export type QuestionData = { over: string; title: string; text: string; more?: { title: string; text: string; code?: string }; options: Option[]; /** the talk with the agent that asks */ askHref?: string };
type Props = QuestionData & { words: QuestionWords; draft: Draft; onDraft: (draft: Draft) => void; onAnswer: (answer: { option?: string; text?: string }) => void };

export const OWN = "own-words";

/** What an agent asks: its options, or an answer in own words. Nothing is chosen for the owner; what is begun is kept by whoever shows it. */
export function Question({ over, title, text, more, options, askHref, words, draft, onDraft, onAnswer }: Props) {
  const byKeyboard = useRef(false);
  const own = draft.option === OWN;
  const ready = !!draft.option && (!own || !!draft.text.trim());
  return (
    <Lead over={over} title={title} text={text}>
      {more && <Disclosure className="more-about"><Plain slot="trigger" className="text-button">{more.title}</Plain><DisclosurePanel><p>{more.text}</p>{more.code && <code>{more.code}</code>}</DisclosurePanel></Disclosure>}
      {/* a tap on "own words" goes on into the field; the arrows must stay among the options */}
      <div onKeyDownCapture={() => { byKeyboard.current = true; }} onPointerDownCapture={() => { byKeyboard.current = false; }}>
      <RadioGroup className="options" value={draft.option ?? null} onChange={(option) => onDraft({ ...draft, option })}>
        <Label className="unseen">{title}</Label>
        {[...options, { id: OWN, label: words.own } as Option].map((one) => (
          <Radio key={one.id} value={one.id} className="option"><span className="dot" /><span><b>{one.label}</b>{one.advised && <em>{words.advised}</em>}{one.detail && <span className="small">{one.detail}</span>}</span></Radio>
        ))}
      </RadioGroup>
      </div>
      {own && <TextField className="field" aria-label={words.own} value={draft.text} onChange={(next) => onDraft({ ...draft, text: next })} autoFocus={!byKeyboard.current}><TextArea rows={3} placeholder={words.ownPlaceholder} /></TextField>}
      <div className="acts stick"><Button kind="need" isDisabled={!ready} onPress={() => onAnswer(own ? { text: draft.text.trim() } : { option: draft.option })}>{draft.option ? words.answer : words.choose}</Button></div>
      {askHref && <Link className="text-button" href={askHref}>{words.ask}</Link>}
    </Lead>
  );
}
