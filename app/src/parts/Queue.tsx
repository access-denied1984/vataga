import { type PointerEvent, useEffect, useRef, useState } from "react";
import { Menu, MenuItem, Popover } from "react-aria-components";
import { Icon } from "./Icon";
import { type Task, TaskWords } from "./TaskRow";

export type QueueWords = { list: string; move: string; first: string; higher: string; lower: string; remove: string };
/** `tasks` is the whole queue, `shown` how many of its first are drawn: a task can be moved lower than the last that is seen. */
type Props = { tasks: Task[]; shown?: number; words: QueueWords; onOrder: (ids: string[]) => void; onRemove: (id: string) => void };
type Box = { top: number; height: number };
type Start = { id: string; from: number; y: number; boxes: Box[] };
type Drag = { id: string; from: number; to: number; dy: number; height: number };

const STARTS_AFTER = 6;   // px: a finger that moves less has tapped

/**
 * The queue in its order. The grip is dragged with a finger or a mouse; a tap on it, or the keyboard, opens a menu that does the same.
 * The drag is made of pointer events: the drag and drop of the browser does not start with a finger everywhere.
 */
export function Queue({ tasks, shown = tasks.length, words, onOrder, onRemove }: Props) {
  const list = useRef<HTMLUListElement>(null);
  const grip = useRef<HTMLButtonElement | null>(null);
  const held = useRef<Start | null>(null);
  const moved = useRef(false);
  const removedAt = useRef<number | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const ids = tasks.map((task) => task.id);

  // the button that had the focus is gone with its task: the focus goes to the task that took its place
  useEffect(() => {
    if (removedAt.current === null) return;
    const grips = list.current?.querySelectorAll<HTMLButtonElement>(".grip");
    const next = grips?.[Math.min(removedAt.current, grips.length - 1)];
    removedAt.current = null;
    const wait = setTimeout(() => next?.focus());   // after the menu has given the focus back
    return () => clearTimeout(wait);
  }, [tasks]);

  const put = (id: string, to: number) => {
    const rest = ids.filter((one) => one !== id);
    onOrder([...rest.slice(0, to), id, ...rest.slice(to)]);
  };
  const start = (event: PointerEvent, id: string, from: number) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    moved.current = false;
    // measured once: the rows move aside while one is dragged
    const boxes = [...list.current!.children].map((row) => ({ top: (row as HTMLElement).offsetTop, height: (row as HTMLElement).offsetHeight }));
    held.current = { id, from, y: event.clientY, boxes };
  };
  const placeOf = (event: PointerEvent, { from, boxes }: Start) => {
    const y = event.clientY - list.current!.getBoundingClientRect().top;   // the boxes are measured from the top of the list too
    return boxes.filter((box, at) => at !== from && y > box.top + box.height / 2).length;
  };
  const go = (event: PointerEvent) => {
    const from = held.current;
    if (!from) return;
    const dy = event.clientY - from.y;
    if (Math.abs(dy) > STARTS_AFTER) moved.current = true;
    if (moved.current) setDrag({ id: from.id, from: from.from, dy, to: placeOf(event, from), height: from.boxes[from.from].height });
  };
  const stop = () => { held.current = null; setDrag(null); };
  // read from the event and not from what was drawn last: a quick finger lets go before that
  const end = (event: PointerEvent) => {
    const from = held.current;
    if (from && Math.abs(event.clientY - from.y) > STARTS_AFTER) moved.current = true;
    if (from && moved.current && placeOf(event, from) !== from.from) put(from.id, placeOf(event, from));
    stop();
  };
  const act = (key: string) => {
    const id = menu!;
    const at = ids.indexOf(id);
    if (key === "remove") { removedAt.current = at; onRemove(id); }
    else put(id, key === "first" ? 0 : key === "higher" ? at - 1 : at + 1);
  };
  /** Where a row stands while another is dragged past it. */
  const placeNow = (at: number) => {
    if (!drag) return at;
    if (at === drag.from) return drag.to;
    if (at > drag.from && at <= drag.to) return at - 1;
    return at < drag.from && at >= drag.to ? at + 1 : at;
  };
  const at = menu ? ids.indexOf(menu) : -1;

  return (
    <>
      <ul className="queue" ref={list} aria-label={words.list} data-sorting={drag ? true : undefined}>
        {tasks.slice(0, shown).map((task, index) => {
          const dragged = drag?.id === task.id;
          const shift = dragged ? drag.dy : (placeNow(index) - index) * (drag?.height ?? 0);
          return (
            <li key={task.id} className="row" data-dragging={dragged || undefined} style={shift ? { transform: `translateY(${shift}px)` } : undefined}>
              <a className="open" href={`#/task/${task.id}`}><TaskWords task={task} place={placeNow(index) + 1} /></a>
              <button
                type="button" className="grip" aria-haspopup="menu" aria-expanded={menu === task.id} aria-label={`${words.move}: ${task.title}`}
                onPointerDown={(event) => start(event, task.id, index)} onPointerMove={go} onPointerUp={end} onPointerCancel={stop}
                onClick={(event) => { if (moved.current) { moved.current = false; return; } grip.current = event.currentTarget; setMenu(task.id); }}
              ><Icon name="grip" /></button>
            </li>
          );
        })}
      </ul>
      <Popover triggerRef={grip} isOpen={menu !== null} onOpenChange={(open) => { if (!open) setMenu(null); }} placement="bottom end" className="menu">
        <Menu aria-label={words.move} autoFocus="first" onAction={(key) => act(String(key))} onClose={() => setMenu(null)} disabledKeys={[...(at <= 0 ? ["first", "higher"] : []), ...(at === ids.length - 1 ? ["lower"] : [])]}>
          <MenuItem id="first" className="menu-item">{words.first}</MenuItem>
          <MenuItem id="higher" className="menu-item">{words.higher}</MenuItem>
          <MenuItem id="lower" className="menu-item">{words.lower}</MenuItem>
          <MenuItem id="remove" className="menu-item">{words.remove}</MenuItem>
        </Menu>
      </Popover>
    </>
  );
}
