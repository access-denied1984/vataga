import { Button as Plain, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { Icon } from "../parts/Icon";
import { Line } from "../parts/Line";
import { Group } from "../parts/TaskRow";
import { useWords } from "../words";
import type { Around } from "./Agents";
import { Frame } from "./Frame";

export type Period = "day" | "week" | "month";
export type Bar = { label: string; value: string; share?: number; text?: string };
export type ReportData = {
  title: string; text?: string; period: Period; earlier: boolean; later: boolean; held: Bar[]; heldText?: string; days: { label: string; merged: number }[]; merged: number;
  writers: Bar[]; writes?: string; helped: { id: string; title: string; number: string; href: string }[]; dear: Bar[]; runs: Bar[];
};

const Bars = ({ bars }: { bars: Bar[] }) => (
  <ul className="bars">{bars.map((one) => <li key={one.label}><span>{one.label}</span><b>{one.value}</b>{one.share !== undefined && <i><i style={{ width: `${one.share * 100}%` }} /></i>}{one.text && <span className="small">{one.text}</span>}</li>)}</ul>
);

/** What was merged in a period, what held it up, who writes well and what it cost. */
export function Report({ data, around, onPeriod, onMove }: { data: ReportData; around: Around; onPeriod: (period: Period) => void; onMove: (by: -1 | 1) => void }) {
  const words = useWords().report;
  const most = Math.max(1, ...data.days.map((one) => one.merged));
  return (
    <Frame section="report" low reads title={data.title} text={data.text} {...around}>
      <div className="periods">
        <ToggleButtonGroup aria-label={words.period} selectionMode="single" disallowEmptySelection selectedKeys={[data.period]} onSelectionChange={(keys) => onPeriod([...keys][0] as Period)}>
          {(["day", "week", "month"] as const).map((one) => <ToggleButton key={one} id={one}>{words[one]}</ToggleButton>)}
        </ToggleButtonGroup>
        <span className="moves"><Plain aria-label={words.earlier} isDisabled={!data.earlier} onPress={() => onMove(-1)}><Icon name="back" /></Plain><Plain aria-label={words.later} isDisabled={!data.later} onPress={() => onMove(1)}><Icon name="right" /></Plain></span>
      </div>
      {data.held.length > 0 && <Group title={words.held}><Bars bars={data.held} />{data.heldText && <p className="hint">{data.heldText}</p>}</Group>}
      <Group title={words.merged}>
        {data.days.length > 1 && <ol className="days">{data.days.map((one) => <li key={one.label}><b>{one.merged}</b><i style={{ height: `${Math.round((one.merged / most) * 84)}px` }} /><span>{one.label}</span></li>)}</ol>}
        {data.merged ? <Line label={words.all(data.merged)} href="#/all/done" /> : <p className="empty">{words.nothing}</p>}
      </Group>
      {data.writers.length > 0 && <Group title={words.writers}><Bars bars={data.writers} />{data.writes && <Line label={words.writes} detail={data.writes} href="#/agents/role/author" />}<p className="hint">{words.writersText}</p></Group>}
      {data.helped.length > 0 && <Group title={words.helped} count={data.helped.length}>{data.helped.map((one) => <Line key={one.id} label={one.title} value={<span className="line-pick">{one.number}</span>} href={one.href} />)}</Group>}
      {data.dear.length > 0 && <Group title={words.dear}><Bars bars={data.dear} /><p className="hint">{words.dearText}</p></Group>}
      {data.runs.length > 0 && <Group title={words.runs}><Bars bars={data.runs} /></Group>}
    </Frame>
  );
}
