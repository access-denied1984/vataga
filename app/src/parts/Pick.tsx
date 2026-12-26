import { type ReactNode, useState } from "react";
import { Button, Label, Radio, RadioGroup } from "react-aria-components";
import { Icon } from "./Icon";
import { Sheet } from "./Sheet";

export type PickOption = { id: string; label: string; detail?: string; off?: boolean };

export const Options = ({ label, options, value, onChange }: { label: string; options: PickOption[]; value?: string; onChange: (id: string) => void }) => (
  <RadioGroup className="options" value={value ?? null} onChange={onChange}>
    <Label className="unseen">{label}</Label>
    {options.map((one) => <Radio key={one.id} value={one.id} isDisabled={one.off} className="option"><span className="dot" /><span><b>{one.label}</b>{one.detail && <span className="small">{one.detail}</span>}</span></Radio>)}
  </RadioGroup>
);

type Props = { label: string; detail?: string; options: PickOption[]; value: string; done: string; /** why the last choice was not taken */ failed?: string; onChange: (id: string) => void };

/** A row with one of several values; the values are chosen in a sheet, where each says what it means. */
export function Pick({ label, detail, options, value, done, failed, onChange }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button className="line" onPress={() => setOpen(true)}><span className="line-words">{label}{detail && <span className="small">{detail}</span>}</span><span className="line-pick">{options.find((one) => one.id === value)?.label}</span><Icon name="right" /></Button>
      {failed && !open && <p className="wrong in-row" role="alert">{failed}</p>}
      <Sheet title={label} isOpen={open} onClose={() => setOpen(false)}><Options label={label} options={options} value={value} onChange={onChange} />{failed && <p className="wrong" role="alert">{failed}</p>}<SheetEnd label={done} onPress={() => setOpen(false)} /></Sheet>
    </>
  );
}
export const SheetEnd = ({ label, onPress }: { label: ReactNode; onPress: () => void }) => <Button className="plain-button" onPress={onPress}>{label}</Button>;
