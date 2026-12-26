import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";
import { Queue } from "../parts/Queue";
import type { Task } from "../parts/TaskRow";
import { type Language, useWords } from "../words";
import type { Around } from "./Agents";
import { homeOf } from "./home.data";
import { AllTasks, Journal } from "./Lists";

const around: Around = { waiting: 2, notices: 2, paused: false, onPause: fn(), onAdd: fn() };
export default { title: "3 Screens/Lists and journal", parameters: { screen: true } } satisfies Meta;

function Live({ language, at }: { language: Language; at: string }) {
  const words = useWords();
  const data = homeOf("many", language);
  const [status, setStatus] = useState(at);
  const [queue, setQueue] = useState(data.queue);
  const rows = (lines: typeof queue, sign: Task["status"]): Task[] => lines.map((one) => ({ ...one, status: sign, statusLabel: words.status[sign] }));
  const lists: Record<string, Task[]> = { need: rows(data.need, "need"), run: rows(data.run, "run"), queue: rows(queue, "queue"), done: rows(data.done, "done") };
  lists.all = [...lists.need, ...lists.run, ...lists.queue, ...lists.done];
  const label: Record<string, string> = { all: words.all.title, need: words.groups.need, run: words.groups.run, queue: words.groups.queue, done: words.groups.done };
  return (
    <AllTasks statuses={["all", "need", "run", "queue", "done"].map((id) => ({ id, label: label[id], count: lists[id].length }))} status={status} tasks={lists[status]} around={around} onStatus={setStatus}>
      {status === "queue" && <Queue tasks={lists.queue} words={words.queue} onOrder={(ids) => setQueue(ids.map((id) => queue.find((one) => one.id === id)!))} onRemove={(id) => setQueue(queue.filter((one) => one.id !== id))} />}
    </AllTasks>
  );
}
type Canvas = ReturnType<typeof within>;
const story = (at: string, play: (canvas: Canvas, root: HTMLElement) => Promise<void>): StoryObj => ({ render: (_, { globals }) => <Live key={globals.language} language={globals.language} at={at} />, play: async ({ canvasElement, globals }) => { if (globals.language === "ru") await play(within(canvasElement), canvasElement); } });
export const All = story("all", async (canvas) => {
  await userEvent.type(canvas.getByRole("searchbox"), "ыыы");
  expect(canvas.getByText("Такой задачи нет.")).toBeVisible();
  await userEvent.clear(canvas.getByRole("searchbox"));
  await userEvent.click(canvas.getByRole("button", { name: "Другой статус" }));
  await userEvent.click(await within(document.body).findByRole("menuitemradio", { name: /Очередь/ }));
  expect(await canvas.findByRole("heading", { level: 1, name: "Очередь" })).toBeVisible();
});
export const WholeQueue = story("queue", async (_, root) => { expect(root.querySelectorAll(".queue .row").length).toBeGreaterThan(3); });
export const TheJournal: StoryObj = {
  render: (_, { globals }) => { const say = (en: string, ru: string) => (globals.language === "ru" ? ru : en); return <Journal around={around} taskHref="#/task/1526" task={say("A task is not merged while its examples are off, #1526", "Не сливать задачу, пока её примеры выключены, #1526")} days={[{ title: say("Today", "Сегодня"), entries: [
    { id: "6", at: "15:54", text: say("An agent asked you", "Агент спросил тебя"), more: say("Who adds the missing line to the test stand?", "Кто добавит недостающую строку в тестовый стенд?") }, { id: "5", at: "15:47", text: say("An agent began the second step", "Агент начал второй шаг") }, { id: "4", at: "15:46", text: say("The tests of the first step passed", "Тесты первого шага прошли") }, { id: "3", at: "15:39", text: say("An agent began the first step", "Агент начал первый шаг") }, { id: "2", at: "15:37", text: say("The task was taken from the queue", "Задача взята из очереди") },
  ] }]} />; },
  play: async ({ canvasElement, globals }) => { if (globals.language !== "ru") return; const canvas = within(canvasElement); await userEvent.click(canvas.getByText("Агент спросил тебя")); expect(canvas.getByText(/Кто добавит недостающую/)).toBeVisible(); },
};
