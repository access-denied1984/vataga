import { useEffect } from "react";
import { Button } from "react-aria-components";

type Props = { text: string; action?: string; onUndo?: () => void; onGone: () => void; seconds?: number };

/** Says what was done and, with an `action`, lets it be taken back for a while. Give it a new `key` for each thing done. */
export function Undo({ text, action, onUndo, onGone, seconds = 8 }: Props) {
  useEffect(() => {
    const wait = setTimeout(onGone, seconds * 1000);
    return () => clearTimeout(wait);
    // the time is counted once, from when it is shown
  }, []);
  return <div className="undo" role="status"><span>{text}</span>{action && <Button onPress={onUndo}>{action}</Button>}</div>;
}
