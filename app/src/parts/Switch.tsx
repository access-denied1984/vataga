import { Switch as Base, type SwitchProps } from "react-aria-components";

type Props = Omit<SwitchProps, "children"> & { label: string; hint?: string };

export const Switch = ({ label, hint, ...rest }: Props) => (
  <Base {...rest} className="switch"><span>{label}{hint && <span className="small">{hint}</span>}</span><span className="track" /></Base>
);
