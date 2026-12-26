import { Button, Group, Input, Label, NumberField } from "react-aria-components";
import { Icon } from "./Icon";

type Props = { label: string; detail?: string; unit?: string; step?: number; less: string; more: string; value: number; onChange: (value: number) => void; min?: number; max?: number };

/** A small number changed by one: with two buttons, or typed. */
export const Stepper = ({ label, detail, unit, step, less, more, value, onChange, min = 1, max }: Props) => (
  <NumberField className="stepper" data-wide={detail !== undefined || unit !== undefined || undefined} step={step} value={value} minValue={min} maxValue={max} onChange={(next) => { if (!Number.isNaN(next)) onChange(next); }}>
    <Label>{label}{detail && <span className="small">{detail}</span>}</Label>
    <Group className="stepper-buttons"><Button slot="decrement" aria-label={less}><Icon name="minus" /></Button><Input />{unit && <span className="unit">{unit}</span>}<Button slot="increment" aria-label={more}><Icon name="plus" /></Button></Group>
  </NumberField>
);
