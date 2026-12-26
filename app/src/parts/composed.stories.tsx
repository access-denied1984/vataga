import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import { type Draft, Question } from "./Question";
import { Queue } from "./Queue";
import { Group, type Task, TaskRow } from "./TaskRow";

export default { title: "2 Composed parts" } satisfies Meta;
const task = (id: string, title: string, status: Task["status"], statusLabel: string, note?: string): Task => ({ id, number: `#${id}`, title, status, statusLabel, note });
const QUEUE = [task("21", "The list shows the export errors", "queue", "In the queue", "Starts next"), task("22", "A long title that takes more than one line on a phone and must not push the number out", "queue", "In the queue"), task("23", "Update the README", "queue", "In the queue", "Waits for #21")];

export const Rows: StoryObj = {
  render: () => <><Group title="Waits for you" count={2}><TaskRow task={task("12", "Show the discount in the cart", "need", "Needs you", "Can be merged")} /><TaskRow task={task("14", "The export fails on an empty list", "need", "Needs you", "An agent asks")} /></Group><Group title="In work" count={1}><TaskRow task={task("15", "The search finds words with an accent", "run", "In work", "Claude writes the code")} /></Group></>,
  play: async ({ canvasElement }) => expect(within(canvasElement).getByRole("link", { name: /Show the discount/ })).toHaveAttribute("href", "#/task/12"),
};

const WORDS = { list: "Queue", move: "Move", first: "Make it the first", higher: "Higher", lower: "Lower", remove: "Take out of the queue" };
const Live = () => {
  const [tasks, set] = useState(QUEUE);
  return <Group title="Queue" count={tasks.length}><Queue words={WORDS} tasks={tasks} onOrder={(ids) => set(ids.map((id) => tasks.find((one) => one.id === id)!))} onRemove={(id) => set(tasks.filter((one) => one.id !== id))} /></Group>;
};
const order = (root: HTMLElement) => [...root.querySelectorAll(".queue .number")].map((one) => one.textContent);
const grip = (root: HTMLElement, title: RegExp) => within(root).getByRole("button", { name: title });

export const QueueByMenu: StoryObj = {
  render: () => <Live />,
  play: async ({ canvasElement }) => {
    grip(canvasElement, /Move: Update the README/).focus();
    await userEvent.keyboard("{Enter}");
    const page = within(document.body);
    await userEvent.click(await page.findByRole("menuitem", { name: "Make it the first" }));
    await waitFor(() => expect(order(canvasElement)).toEqual(["#23", "#21", "#22"]));
    await userEvent.click(grip(canvasElement, /Move: The list shows/));
    await userEvent.click(await page.findByRole("menuitem", { name: "Take out of the queue" }));
    await waitFor(() => expect(order(canvasElement)).toEqual(["#23", "#22"]));
  },
};
export const QueueByDragging: StoryObj = {
  render: () => <Live />,
  play: async ({ canvasElement }) => {
    const from = grip(canvasElement, /Move: The list shows/);
    const [a, z] = [from, grip(canvasElement, /Move: Update the README/)].map((one) => one.getBoundingClientRect());
    from.setPointerCapture = () => {};   // a made up pointer cannot be captured
    const send = (type: string, y: number) => from.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerId: 1, pointerType: "touch", button: 0, clientX: a.x + 5, clientY: y }));
    send("pointerdown", a.y + 10);
    for (const y of [a.y + 30, z.bottom + 6]) send("pointermove", y);   // at once, as a quick finger does
    send("pointerup", z.bottom + 6);
    await waitFor(() => expect(order(canvasElement)).toEqual(["#22", "#23", "#21"]));
  },
};

const answered = fn();
const Asked = () => {
  const [draft, onDraft] = useState<Draft>({ text: "" });
  return <Question over="An agent asks" title="Should an empty list be exported?" text="The export fails when the list is empty. The task does not say what is expected." options={[{ id: "file", label: "Yes, an empty file", detail: "The same as the other formats do", advised: true }, { id: "say", label: "No, say that there is nothing to export" }]} words={{ answer: "Answer", own: "In my own words", ownPlaceholder: "What to do", choose: "Choose one", advised: "Advised" }} draft={draft} onDraft={onDraft} onAnswer={answered} />;
};
export const AgentQuestion: StoryObj = {
  render: () => <Asked />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    answered.mockClear();
    expect(canvas.getByRole("button", { name: "Choose one" })).toBeDisabled();
    await userEvent.click(canvas.getByRole("radio", { name: /empty file/ }));
    await userEvent.click(canvas.getByRole("button", { name: "Answer" }));
    expect(answered).toHaveBeenCalledWith({ option: "file" });
  },
};
