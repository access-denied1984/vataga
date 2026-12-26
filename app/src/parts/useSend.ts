import { useState } from "react";

/** What the engine says of something sent to it. Without a promise the thing is taken at once. */
export type Sent = { ok: true } | { ok: false; text: string };
export type Sending = void | Promise<Sent>;

/** Sends what was written and calls `done` only when it has arrived: until then, and when it has not, the text stays. */
export function useSend() {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string>();
  const send = (sending: Sending, done: () => void) => {
    setFailed(undefined);
    if (!sending) return done();
    setBusy(true);
    sending.then((one) => { setBusy(false); if (one.ok) done(); else setFailed(one.text); });
  };
  return { busy, failed, send };
}
