import { FieldError, Input, Label, Text, TextArea, TextField, type TextFieldProps } from "react-aria-components";

type Props = TextFieldProps & { label: string; hint?: string; error?: string; lines?: number; placeholder?: string; /** Enter in a field of one line */ onEnter?: () => void };

/** A line or a text the owner writes, with what is wrong with it under it. */
export const Field = ({ label, hint, error, lines = 1, placeholder, onEnter, ...rest }: Props) => (
  <TextField {...rest} className="field" isInvalid={!!error}>
    <Label>{label}</Label>
    {lines > 1 ? <TextArea rows={lines} placeholder={placeholder} /> : <Input placeholder={placeholder} onKeyDown={(event) => { if (event.key === "Enter" && onEnter) { event.preventDefault(); onEnter(); } }} />}
    {hint && !error && <Text slot="description">{hint}</Text>}
    <FieldError>{error}</FieldError>
  </TextField>
);
