import { Button as Base, type ButtonProps } from "react-aria-components";

export type ButtonKind = "main" | "need" | "quiet" | "danger";

/** One action. `need` is only for what waits for the owner. */
export const Button = ({ kind = "main", ...rest }: ButtonProps & { kind?: ButtonKind }) => <Base {...rest} className="button" data-kind={kind} />;
