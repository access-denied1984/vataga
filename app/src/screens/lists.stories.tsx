import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";
import { Queue, QueueFoot } from "../parts/Queue";
import type { Task } from "../parts/TaskRow";
import { type Language, useWords } from "../words";
import type { Around } from "./Agents";
import { homeOf } from "./home.data";
import { AllTasks, Journal, type TaskList } from "./Lists";

const around: Around = { waiting: 2, notices: 2, paused: false, onPause: fn(), onAdd: fn() };
export default { title: "3 Screens/Lists and journal", parameters: { screen: true } } satisfies Meta;

function Live({ language, at }: { language: Language; at: string }) {
  const words = useWords();
  const data = homeOf("many", language);
  const [status, setStatus] = useState(at);
  const [queue, setQueue] = useState(data.queue);
  const [agents, setAgents] = useState(4);
  const say = (en: string, ru: string) => (language === "ru" ? ru : en);
  const rows = (lines: typeof queue, sign: Task["status"], statusLabel = words.status[sign]): Task[] => lines.map((one) => ({ ...one, status: sign, statusLabel }));
  const made = (status: Task["status"], statusLabel: string, all: [number, string, string, string?, string?][]): Task[] => all.map(([id, en, ru, noteEn, noteRu]) => ({ id: String(id), number: `#${id}`, title: say(en, ru), note: noteEn && say(noteEn, noteRu!), status, statusLabel }));
  const need = rows(data.need, "need"), mentions = rows(data.mentions, "need"), failed = rows(data.failed, "failed"), run = rows(data.run, "run"), queued = rows(queue, "queue"), done = rows(data.done, "done");
  const idle = say("Not in the queue", "Не в очереди"), stoppedNow = say("Stopped", "Остановлена");
  const fresh = made("queue", idle, [[1544, "A task that breaks the rules is not started", "Задача, которая нарушает правила, не запускается"], [1507, "The app says why a machine takes no tasks", "Приложение говорит, почему машина не берёт задачи"]]);
  const epics = made("queue", idle, [[1518, "The brand of kochet", "Бренд kochet", "4 tasks", "4 задачи"]]);
  const findings = made("need", say("Finding", "Находка"), [[1546, "The test of the settings barely keeps to its time", "Тест настроек едва укладывается в предел времени", "Noticed at #1526", "Замечено в #1526"]]);
  const stopped = made("queue", stoppedNow, [[1166, "The page shows the machines", "Страница показывает машины", "Stopped by you yesterday", "Остановлена тобой вчера"]]);
  const yesterday = made("done", words.status.done, [[1472, "The page of tasks shows the problems", "Страница задач показывает проблемы", "Merged at 08:32", "Слито в 08:32"], [1471, "A closed subscription is a problem like any other", "Закрытая подписка считается обычной проблемой", "Merged at 06:27", "Слито в 06:27"]]);
  const lists: TaskList[] = [
    { id: "all", label: words.all.title, tasks: [...need, ...mentions, ...failed, ...run, ...queued, ...fresh, ...epics, ...findings, ...stopped, ...done] }, { id: "need", label: words.groups.need, tasks: need }, { id: "mentions", label: words.groups.mentions, tasks: mentions }, { id: "failed", label: words.groups.failed, tasks: failed },
    { id: "run", label: words.groups.run, tasks: run }, { id: "queue", label: words.groups.queue, tasks: queued }, { id: "done", label: say("Done", "Сделано"), tasks: done, before: [{ title: say("24 December, Thursday", "24 декабря, четверг"), tasks: yesterday }] },
    { id: "new", label: idle, tasks: fresh }, { id: "epics", label: say("Epics", "Эпики"), tasks: epics }, { id: "found", label: say("Findings", "Находки"), tasks: findings }, { id: "stopped", label: say("Stopped", "Остановлены"), tasks: stopped },
  ];
  return (
    <AllTasks lists={lists} status={status} around={around} onStatus={setStatus}>
      {status === "queue" && <><Queue tasks={queued} words={words.queue} onOrder={(ids) => setQueue(ids.map((id) => queue.find((one) => one.id === id)!))} onRemove={(id) => setQueue(queue.filter((one) => one.id !== id))} /><QueueFoot words={words.queue} agents={agents} onAdd={around.onAdd} onAgents={setAgents} /></>}
    </AllTasks>
  );
}
type Canvas = ReturnType<typeof within>;
const story = (at: string, play: (canvas: Canvas, root: HTMLElement) => Promise<void>): StoryObj => ({ render: (_, { globals }) => <Live key={globals.language} language={globals.language} at={at} />, play: async ({ canvasElement, globals }) => { if (globals.language === "ru") await play(within(canvasElement), canvasElement); } });
export const All = story("all", async (canvas) => {
  await userEvent.type(canvas.getByRole("searchbox"), "ыыы");
  expect(canvas.getByText("Такой задачи нет.")).toBeVisible();
  await userEvent.clear(canvas.getByRole("searchbox"));
  await userEvent.click(canvas.getByRole("button", { name: /^Очередь/ }));
  expect(await canvas.findByRole("heading", { level: 1, name: "Очередь" })).toBeVisible();
});
export const WholeQueue = story("queue", async (_, root) => { expect(root.querySelectorAll(".queue .row").length).toBeGreaterThan(3); });
export const FoundInAnotherStatus = story("queue", async (canvas) => {
  expect(canvas.getByRole("button", { name: /Больше агентов/ })).toBeVisible();
  await userEvent.type(canvas.getByRole("searchbox"), "1526");
  expect(canvas.getByRole("heading", { name: /В других статусах 1/ })).toBeVisible();
  expect(canvas.getByRole("link", { name: /Не сливать задачу/ })).toBeVisible();
  expect(canvas.queryByText("Такой задачи нет.")).toBeNull();
});
export const OnAPhone: StoryObj = { ...story("done", async (canvas) => {
  expect(canvas.getByRole("heading", { name: /24 декабря, четверг/ })).toBeVisible();
  await userEvent.click(canvas.getByRole("button", { name: "Другой статус" }));
  await userEvent.click(await within(document.body).findByRole("menuitemradio", { name: /Остановлены/ }));
  expect(await canvas.findByRole("link", { name: /Страница показывает машины/ })).toBeVisible();
}), globals: { viewport: { value: "phone" } } };
export const TheJournal: StoryObj = {
  render: (_, { globals }) => { const say = (en: string, ru: string) => (globals.language === "ru" ? ru : en); return <Journal around={around} taskHref="#/task/1526" task={say("A task is not merged while its examples are off, #1526", "Не сливать задачу, пока её примеры выключены, #1526")} days={[{ title: say("Today", "Сегодня"), entries: [
    { id: "6", at: "15:54", text: say("An agent asked you", "Агент спросил тебя"), more: say("Who adds the missing line to the test stand?", "Кто добавит недостающую строку в тестовый стенд?") }, { id: "5", at: "15:47", text: say("An agent began the second step", "Агент начал второй шаг") }, { id: "4", at: "15:46", text: say("The tests of the first step passed", "Тесты первого шага прошли") }, { id: "3", at: "15:39", text: say("An agent began the first step", "Агент начал первый шаг") }, { id: "2", at: "15:37", text: say("The task was taken from the queue", "Задача взята из очереди") },
  ] }]} />; },
  play: async ({ canvasElement, globals }) => { if (globals.language !== "ru") return; const canvas = within(canvasElement); await userEvent.click(canvas.getByText("Агент спросил тебя")); expect(canvas.getByText(/Кто добавит недостающую/)).toBeVisible(); },
};
