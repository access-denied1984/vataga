import type { ReactNode } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";

type Props = { title: string; text?: string; isOpen: boolean; onClose: () => void; children: ReactNode };

/** A window over the page: Escape, a tap beside it and its last button close it, and the focus returns to where it was. */
export const Sheet = ({ title, text, isOpen, onClose, children }: Props) => (
  <ModalOverlay className="sheet-back" isOpen={isOpen} onOpenChange={(open) => { if (!open) onClose(); }} isDismissable>
    <Modal className="sheet"><Dialog><Heading slot="title">{title}</Heading>{text && <p>{text}</p>}{children}</Dialog></Modal>
  </ModalOverlay>
);

export const Choice = ({ label, detail, onPress }: { label: string; detail?: string; onPress: () => void }) => (
  <Button className="choice" onPress={onPress}><b>{label}</b>{detail && <span className="small">{detail}</span>}</Button>
);
