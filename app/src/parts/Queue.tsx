import { type PointerEvent, useRef, useState } from "react";
import { Menu, MenuItem, Popover } from "react-aria-components";
import { Icon } from "./Icon";
import { type Task, TaskWords } from "./TaskRow";

export type QueueWords = { list: string; move: string; first: string; higher: string; lower: string; remove: string };
type Props = { tasks: Task[]; words: QueueWords; onOrder: (ids: string[]) => void; onRemove: (id: string) => void };
type Start = { id: string; from: number; y: number };
type Drag = { id: string; from: number; to: number; dy: number };

const STARTS_AFTER = 6;   // px: a finger that moves less has tapped

/**
 * The queue in its order. The grip is dragged with a finger or a mouse; a tap on it, or the keyboard, opens a menu that does the same.
 * The drag is made of pointer events: the drag and drop of the browser does not start with a finger everywhere.
 */
export function Queue({ tasks, words, onOrder, onRemove }: Props) {
  const list = useRef<HTMLUListElement>(null);
  const grip = useRef<HTMLButtonElement | null>(null);
  const held = useRef<Start | null>(null);
  const moved = useRef(false);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const ids = tasks.map((task) => task.id);

  const put = (id: string, to: number) => {
    const rest = ids.filter((one) => one !== id);
    onOrder([...rest.slice(0, to), id, ...rest.slice(to)]);
  };
  const start = (event: PointerEvent, id: string, from: number) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    moved.current = false;
    held.current = { id, from, y: event.clientY };
  };
  // Where the row would stand now. Read from the event and not from what was drawn last: a quick finger lets go before that.
  const placeOf = (event: PointerEvent, from: number) =>
    [...list.current!.children].filter((_, at) => at !== from).map((row) => row.getBoundingClientRect()).filter((box) => event.clientY > box.top + box.height / 2).length;
  const go = (event: PointerEvent) => {
    if (!held.current) return;
    const { id, from, y } = held.current;
    const dy = event.clientY - y;
    if (Math.abs(dy) > STARTS_AFTER) moved.current = true;
    if (moved.current) setDrag({ id, from, dy, to: placeOf(event, from) });
  };
  const stop = () => { held.current = null; setDrag(null); };
  const end = (event: PointerEvent) => {
    const start = held.current;
    if (start && Math.abs(event.clientY - start.y) > STARTS_AFTER) moved.current = true;
    if (start && moved.current && placeOf(event, start.from) !== start.from) put(start.id, placeOf(event, start.from));
    stop();
  };
  const act = (key: string) => {
    const id = menu!;
    const at = ids.indexOf(id);
    if (key === "remove") onRemove(id);
    else put(id, key === "first" ? 0 : key === "higher" ? at - 1 : at + 1);
  };
  const line = (at: number) => {
    if (!drag || drag.to === drag.from) return undefined;
    if (at === drag.to && drag.to < drag.from) return "above";
    return at === drag.to && drag.to > drag.from ? "below" : undefined;
  };
  const at = menu ? ids.indexOf(menu) : -1;

  return (
    <>
      <ul className="queue" ref={list} aria-label={words.list}>
        {tasks.map((task, index) => {
          const dragged = drag?.id === task.id;
          return (
            <li key={task.id} className="row" data-line={line(index)} data-dragging={dragged || undefined} style={dragged ? { transform: `translateY(${drag.dy}px)` } : undefined}>
              <a className="open" href={`#/task/${task.id}`}><TaskWords task={task} place={index + 1} /></a>
              <button
                type="button" className="grip" aria-haspopup="menu" aria-expanded={menu === task.id} aria-label={`${words.move}: ${task.title}`}
                onPointerDown={(event) => start(event, task.id, index)} onPointerMove={go} onPointerUp={end} onPointerCancel={stop}
                onClick={(event) => { if (moved.current) { moved.current = false; return; } grip.current = event.currentTarget; setMenu(task.id); }}
              ><Icon name="grip" /></button>
            </li>
          );
        })}
      </ul>
      <Popover triggerRef={grip} isOpen={menu !== null} onOpenChange={(open) => { if (!open) setMenu(null); }} placement="bottom end" className="menu app-surface">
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
