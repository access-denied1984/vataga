import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Draft } from "../parts/Question";
import type { Language } from "../words";
import { Task } from "./Task";
import { type TaskState, taskOf } from "./task.data";

const did = { answer: fn(), merge: fn(), back: fn(), act: fn(), offer: fn(), stop: fn() };

function Live({ state, language }: { state: TaskState; language: Language }) {
  const [data, set] = useState(() => taskOf(state, language));
  const [draft, onDraft] = useState<Draft>({ text: "" });
  const sent = language === "ru" ? "Отправлено" : "Sent";
  return <Task data={data} waiting={2} notices={2} draft={draft} onDraft={onDraft} onAnswer={did.answer} onMerge={() => { did.merge(); set(taskOf("merging", language)); }} onReturn={did.back} onAct={(id) => { did.act(id); if (id === "cancel") set(taskOf(state, language)); }} onOffer={did.offer} onStop={did.stop} onPause={fn()} onAdd={fn()}
    onRemark={(text) => set({ ...data, remarks: [...data.remarks, { id: String(data.remarks.length + 1), text, state: sent }] })} />;
}
type Canvas = ReturnType<typeof within>;
const story = (state: TaskState, play: (canvas: Canvas, root: HTMLElement) => Promise<void> = async () => {}): StoryObj => ({
  render: (_, { globals }) => <Live key={globals.language} state={state} language={globals.language} />,
  play: async ({ canvasElement, globals }) => { Object.values(did).forEach((one) => one.mockClear()); if (globals.language === "ru") await play(within(canvasElement), canvasElement); },
});
export default { title: "3 Screens/A task", parameters: { screen: true } } satisfies Meta;

export const Asks = story("ask", async (canvas) => {
  expect(canvas.getByRole("button", { name: "Выбери ответ" })).toBeDisabled();
  await userEvent.click(canvas.getByRole("radio", { name: /Ответить по-своему/ }));
  const send = canvas.getByRole("button", { name: "Отправить" });
  expect(send).toBeDisabled();
  await userEvent.type(canvas.getByRole("textbox", { name: "Ответить по-своему" }), "Пусть решит ревьюер");
  await userEvent.click(send);
  expect(did.answer).toHaveBeenCalledWith({ text: "Пусть решит ревьюер" });
});
export const CanBeMerged = story("merge", async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Было и стало" }));
  await userEvent.click(await within(document.body).findByRole("button", { name: "Закрыть" }));
  await userEvent.click(await canvas.findByRole("button", { name: "Вернуть на доработку" }));
  await userEvent.type(canvas.getByRole("textbox", { name: "Что исправить" }), "Скидку показать зелёным");
  await userEvent.click(canvas.getByRole("button", { name: "Отправить" }));
  expect(did.back).toHaveBeenCalledWith("Скидку показать зелёным");
  await userEvent.click(canvas.getByRole("button", { name: "Слить" }));
  expect(did.merge).toHaveBeenCalledTimes(1);
  await userEvent.click(await canvas.findByRole("button", { name: "Отменить" }));
  expect(await canvas.findByRole("button", { name: "Слить" })).toBeVisible();
});
export const NothingToShow = story("mergeUnseen", async (canvas) => {
  expect(canvas.getByText(/Показать на экране нечего/)).toBeVisible();
  expect(canvas.getByRole("link", { name: /Посмотреть изменения/ })).toBeVisible();
});
export const InWork = story("run", async (canvas) => {
  await userEvent.type(canvas.getByRole("textbox", { name: "Уточнение к задаче" }), "Не добавляй новых настроек");
  await userEvent.click(canvas.getByRole("button", { name: "Добавить" }));
  await waitFor(() => expect(canvas.getByText("Не добавляй новых настроек")).toBeVisible());
  expect(canvas.getByRole("textbox", { name: "Уточнение к задаче" })).toHaveValue("");
  await userEvent.click(canvas.getByRole("button", { name: /Остановить задачу/ }));
  expect(did.stop).toHaveBeenCalledTimes(1);
});
export const InTheQueue = story("queued", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Поставить первой" })); expect(did.act).toHaveBeenCalledWith("first"); });
export const DidNotWork = story("failed", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Попробовать сейчас" })); expect(did.act).toHaveBeenCalledWith("retry"); });
export const Stopped = story("stopped");
export const Done = story("done", async (canvas) => {
  expect(canvas.getByText(/перед изменением спросит тебя/)).toBeVisible();
  expect(canvas.queryByRole("button", { name: /Остановить/ })).toBeNull();
});
export const AsksBeforeAChange = story("offered", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Да, браться" })); expect(did.offer).toHaveBeenCalledWith("1", true); });
export const OnAPhone: StoryObj = { ...story("ask"), globals: { viewport: { value: "phone" } } };
export const English: StoryObj = { ...story("merge"), globals: { language: "en" }, play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
