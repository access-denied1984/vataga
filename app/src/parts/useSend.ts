import { useState } from "react";
import { useWords } from "../words";

/** What the engine says of something sent to it. Without a promise the thing is taken at once. */
export type Sent = { ok: true } | { ok: false; text: string };
export type Sending = void | Promise<Sent>;

/** A request that broke off is a refusal too: nobody waits for an answer that does not come. */
export const answered = <T,>(sending: Promise<T>, text: string): Promise<T | { ok: false; text: string }> => sending.catch(() => ({ ok: false as const, text }));

/** Sends what was written and calls `done` only when it has arrived: until then, and when it has not, the text stays. */
export function useSend() {
  const { noAnswer } = useWords().form;
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string>();
  const send = (sending: Sending, done: () => void = () => {}) => {
    setFailed(undefined);
    if (!sending) return done();
    setBusy(true);
    answered(sending, noAnswer).then((one) => { setBusy(false); if (one.ok) done(); else setFailed(one.text); });
  };
  return { busy, failed, send, forget: () => setFailed(undefined) };
}
