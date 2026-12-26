import { type ReactNode, useState } from "react";
import { Button as Plain, Link, TextArea, TextField } from "react-aria-components";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { Lead } from "./Lead";
import { Sheet } from "./Sheet";

export type MergeWords = {
  over: string; title: (branch: string) => string; sure: string; before: string; after: string; pictures: string; close: string; tryIt: string; tryText: string;
  changes: string; merge: string; back: string; what: string; send: string;
};
/** `before` and `after`: pictures of the screen; without them `proof` says what shows the result. */
export type MergeData = { over: string; branch: string; text: string; checks: string[]; before?: ReactNode; after?: ReactNode; proof?: string; tryUrl?: string; changesUrl: string; changes: string };
type Props = { data: MergeData; words: MergeWords; onMerge: () => void; onReturn: (remark: string) => void };

/** The decision to merge, with how to make sure: what was checked, how it looked and looks, a link to try it, the changes. */
export function Merge({ data, words, onMerge, onReturn }: Props) {
  const [big, setBig] = useState(false);
  const [returns, setReturns] = useState(false);
  const [remark, write] = useState("");
  const pictures = data.before && data.after && <><figure><figcaption>{words.before}</figcaption>{data.before}</figure><figure><figcaption>{words.after}</figcaption>{data.after}</figure></>;
  return (
    <Lead over={data.over} title={words.title(data.branch)} text={data.text}>
      <ul className="checks">{data.checks.map((one) => <li key={one}><Icon name="ok" />{one}</li>)}</ul>
      <div className="proof">
        <h3>{words.sure}</h3>
        {pictures ? <Plain className="pictures" aria-label={words.pictures} onPress={() => setBig(true)}>{pictures}</Plain> : <p>{data.proof}</p>}
        {data.tryUrl && <Link className="choice" href={data.tryUrl} target="_blank"><span><b>{words.tryIt}</b><span className="small">{words.tryText}</span></span><Icon name="right" /></Link>}
        <Link className="choice" href={data.changesUrl} target="_blank"><span><b>{words.changes}</b><span className="small">{data.changes}</span></span><Icon name="right" /></Link>
      </div>
      <div className="acts"><Button kind="need" onPress={onMerge}>{words.merge}</Button><Button kind="quiet" aria-expanded={returns} onPress={() => setReturns(!returns)}>{words.back}</Button></div>
      {returns && <div className="returns"><TextField className="field" aria-label={words.what} value={remark} onChange={write} autoFocus><TextArea rows={3} placeholder={words.what} /></TextField><Button isDisabled={!remark.trim()} onPress={() => onReturn(remark.trim())}>{words.send}</Button></div>}
      <Sheet title={words.pictures} isOpen={big} onClose={() => setBig(false)}><div className="pictures big">{pictures}</div><Plain className="plain-button" onPress={() => setBig(false)}>{words.close}</Plain></Sheet>
    </Lead>
  );
}
