import { FieldError, Input, Label, Text, TextArea, TextField, type TextFieldProps } from "react-aria-components";

type Props = TextFieldProps & { label: string; hint?: string; error?: string; lines?: number; placeholder?: string };

/** A line or a text the owner writes, with what is wrong with it under it. */
export const Field = ({ label, hint, error, lines = 1, placeholder, ...rest }: Props) => (
  <TextField {...rest} className="field" isInvalid={!!error}>
    <Label>{label}</Label>
    {lines > 1 ? <TextArea rows={lines} placeholder={placeholder} /> : <Input placeholder={placeholder} />}
    {hint && !error && <Text slot="description">{hint}</Text>}
    <FieldError>{error}</FieldError>
  </TextField>
);
