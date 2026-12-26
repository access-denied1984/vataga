import { useEffect, useRef, useState } from "react";
import { Button } from "react-aria-components";

type Props = { text: string; action?: string; bad?: boolean; onUndo?: () => void; onGone: () => void; seconds?: number };
const writing = (element: Element | null) => !!element?.matches("input:not([type=checkbox]):not([type=radio]), textarea");

/**
 * Says what was done and, with an `action`, lets it be taken back for a while, also by Ctrl+Z. Give it a new `key` for each thing done.
 * It waits until an open sheet is closed, or it would be neither seen nor read out, and it does not go while the pointer or the focus is on it.
 */
export function Undo({ text, action, bad, onUndo, onGone, seconds = 10 }: Props) {
  const [shown, show] = useState(false);
  const [over, setOver] = useState(false);
  const [focused, setFocused] = useState(false);
  const held = over || focused;
  const before = useRef<Element | null>(null);
  useEffect(() => {
    const look = setInterval(() => {
      if (document.querySelector('[role="dialog"]')) return;
      clearInterval(look);
      before.current = document.activeElement;
      show(true);
    }, 80);
    return () => clearInterval(look);
  }, []);
  useEffect(() => {
    if (!shown || held) return;
    const wait = setTimeout(onGone, seconds * 1000);
    return () => clearTimeout(wait);
  }, [shown, held]);
  const undo = () => {
    const back = before.current;
    onUndo?.();
    setTimeout(() => { if (back instanceof HTMLElement && back.isConnected && document.activeElement === document.body) back.focus(); }, 30);
  };
  useEffect(() => {
    if (!shown || !action) return;
    const key = (event: KeyboardEvent) => { if (event.code === "KeyZ" && (event.ctrlKey || event.metaKey) && !event.shiftKey && !writing(document.activeElement) && !document.querySelector('[role="dialog"]')) { event.preventDefault(); undo(); } };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });
  return (
    <div className="undo" role="status" data-shown={shown || undefined} data-bad={bad || undefined} onPointerEnter={() => setOver(true)} onPointerLeave={() => setOver(false)} onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}>
      {shown && <><span>{text}</span>{action && <Button onPress={undo} aria-keyshortcuts="Control+Z">{action}</Button>}</>}
    </div>
  );
}
