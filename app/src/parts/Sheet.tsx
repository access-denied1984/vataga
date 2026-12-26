import { type ReactNode, useEffect, useRef } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";

type Props = { title: string; text?: string; isOpen: boolean; onClose: () => void; /** changes with each step inside: the pressed button is gone then, so the focus goes on to what comes next */ step?: string; children: ReactNode };
const NEXT = ['[aria-invalid="true"]', "input:not([type=radio]):not([type=checkbox]), textarea", ".sheet-acts .button:not([data-disabled])", ".choice:not(.off)"];

/** A window over the page: Escape, a tap beside it and its last button close it, and the focus returns to where it was. */
export const Sheet = ({ title, text, isOpen, onClose, step, children }: Props) => (
  <ModalOverlay className="sheet-back" isOpen={isOpen} onOpenChange={(open) => { if (!open) onClose(); }} isDismissable>
    <Modal className="sheet"><Dialog><Heading slot="title">{title}</Heading>{text && <p>{text}</p>}{children}<Follow step={step} /></Dialog></Modal>
  </ModalOverlay>
);

function Follow({ step }: { step?: string }) {
  const here = useRef<HTMLSpanElement>(null);
  const seen = useRef(step);
  useEffect(() => {
    if (seen.current === step) return;
    seen.current = step;
    const dialog = here.current!.closest<HTMLElement>('[role="dialog"]')!;
    const next = NEXT.map((one) => dialog.querySelector<HTMLElement>(one)).find(Boolean) ?? dialog;
    const wait = setTimeout(() => next.focus());
    return () => clearTimeout(wait);
  }, [step]);
  return <span ref={here} hidden />;
}

export const Choice = ({ label, detail, onPress }: { label: string; detail?: string; onPress: () => void }) => (
  <Button className="choice" onPress={onPress}><b>{label}</b>{detail && <span className="small">{detail}</span>}</Button>
);
