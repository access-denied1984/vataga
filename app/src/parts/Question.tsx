import { useState } from "react";
import { Label, Radio, RadioGroup } from "react-aria-components";
import { Button } from "./Button";
import { Field } from "./Field";

export type Option = { id: string; label: string; detail?: string };
export type QuestionWords = { answer: string; own: string; ownPlaceholder: string; choose: string };
type Props = { title: string; context: string; options: Option[]; words: QuestionWords; onAnswer: (answer: { option?: string; text?: string }) => void };

const OWN = "own-words";

/** What an agent asks: its options, or an answer in own words. Nothing is chosen for the owner. */
export function Question({ title, context, options, words, onAnswer }: Props) {
  const [chosen, choose] = useState<string | null>(null);
  const [text, write] = useState("");
  const own = chosen === OWN;
  return (
    <section className="question">
      <div><h2>{title}</h2><p>{context}</p></div>
      <RadioGroup className="options" value={chosen} onChange={choose}>
        <Label className="small">{words.choose}</Label>
        {[...options, { id: OWN, label: words.own } as Option].map((one) => (
          <Radio key={one.id} value={one.id} className="option">{one.label}{one.detail && <span className="small">{one.detail}</span>}</Radio>
        ))}
      </RadioGroup>
      {own && <Field label={words.own} lines={3} value={text} onChange={write} placeholder={words.ownPlaceholder} />}
      <Button kind="need" isDisabled={!chosen || (own && !text.trim())} onPress={() => onAnswer(own ? { text: text.trim() } : { option: chosen! })}>{words.answer}</Button>
    </section>
  );
}
