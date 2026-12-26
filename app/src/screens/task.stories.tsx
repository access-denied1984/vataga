import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Draft } from "../parts/Question";
import type { Language } from "../words";
import { Task } from "./Task";
import { cameOf, goesOn, type TaskState, taskOf } from "./task.data";

const did = { answer: fn(), merge: fn(), back: fn(), act: fn(), offer: fn(), stop: fn(), restart: fn() };

function Live({ state, language }: { state: TaskState; language: Language }) {
  const [data, set] = useState(() => taskOf(state, language));
  const [draft, onDraft] = useState<Draft>({ text: "" });
  const sent = language === "ru" ? "Отправлено" : "Sent";
  return <Task data={data} waiting={2} notices={2} draft={draft} onDraft={onDraft} 
    onAnswer={(answer) => { did.answer(answer); set(goesOn(data, answer.text ?? (data.now.kind === "ask" ? data.now.question.options.find((one) => one.id === answer.option)!.label : ""), language)); }} onMerge={() => { did.merge(); set(taskOf("merging", language)); }} onReturn={(remark) => { did.back(remark); set(goesOn(data, remark, language)); }} onAct={(id) => { did.act(id); set(id === "cancel" ? taskOf(state, language) : cameOf(data, id, language)); }} onNewSteps={() => set(cameOf(data, "steps", language))} 
    onOffer={(id, yes) => { did.offer(id, yes); const next = { ...data, remarks: data.remarks!.map((one) => (one.id === id && one.answer ? { ...one, answer: { ...one.answer, offer: false } } : one)) }; set(yes ? goesOn(next, "", language) : next); }}
    onStop={() => { did.stop(); set(taskOf("stopped", language)); }} onRestart={(keep) => { did.restart(keep); set(goesOn(data, "", language)); }} onPause={fn()} onAdd={fn()}
    onRemark={(text) => set({ ...data, remarks: [...data.remarks!, { id: String(data.remarks!.length + 1), text, state: sent }] })} />;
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
  expect(await canvas.findByText("Ты ответил: Пусть решит ревьюер")).toBeVisible();
  expect(canvas.queryByRole("button", { name: "Отправить" })).toBeNull();
});
export const ByKeyboard = story("ask", async (canvas) => {
  canvas.getByRole("radio", { name: /Я уже добавил/ }).focus();
  await userEvent.keyboard("{ArrowDown}{ArrowDown}");
  expect(canvas.getByRole("radio", { name: /Ответить по-своему/ })).toBeChecked();
  await userEvent.keyboard("{ArrowUp}");
  expect(canvas.getByRole("radio", { name: /Разрешить агенту/ })).toBeChecked();
});
export const CanBeMerged = story("merge", async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Было и стало" }));
  await userEvent.click(await within(document.body).findByRole("button", { name: "Закрыть" }));
  await userEvent.click(await canvas.findByRole("button", { name: "Слить" }));
  expect(did.merge).toHaveBeenCalledTimes(1);
  const cancel = await canvas.findByRole("button", { name: "Отменить" });
  await waitFor(() => expect(cancel).toHaveFocus());
  expect(canvas.getByRole("status")).toHaveTextContent("Слияние начнётся через несколько секунд");
  await userEvent.click(cancel);
  await waitFor(() => expect(canvas.getByRole("button", { name: "Слить" })).toHaveFocus());
});
export const Returned = story("merge", async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Вернуть на доработку" }));
  await userEvent.type(canvas.getByRole("textbox", { name: "Что исправить" }), "Скидку показать зелёным");
  await userEvent.click(canvas.getByRole("button", { name: "Отправить" }));
  expect(did.back).toHaveBeenCalledWith("Скидку показать зелёным");
  expect(await canvas.findByText("Ты ответил: Скидку показать зелёным")).toBeVisible();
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
  expect(did.stop).not.toHaveBeenCalled();
  await userEvent.click(await within(document.body).findByRole("button", { name: "Остановить" }));
  expect(did.stop).toHaveBeenCalledTimes(1);
});
export const InTheQueue = story("queued", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Поставить первой" })); expect(did.act).toHaveBeenCalledWith("first"); });
export const DidNotWork = story("failed", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Попробовать сейчас" })); expect(did.act).toHaveBeenCalledWith("retry"); });
export const Stopped = story("stopped", async (canvas, root) => {
  expect(root.querySelector('.status[data-status="run"]')).toBeNull();
  await userEvent.click(canvas.getByRole("button", { name: "Запустить снова" }));
  await userEvent.click(await within(document.body).findByRole("button", { name: /Продолжить с написанного/ }));
  expect(did.restart).toHaveBeenCalledWith(true);
});
export const Done = story("done", async (canvas) => {
  expect(canvas.getByText(/перед изменением спросит тебя/)).toBeVisible();
  expect(canvas.queryByRole("button", { name: /Остановить/ })).toBeNull();
});
export const AsksBeforeAChange = story("offered", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Да, браться" })); expect(did.offer).toHaveBeenCalledWith("1", true); await waitFor(() => expect(canvas.queryByRole("button", { name: "Да, браться" })).toBeNull()); });
export const AttemptsAreUsedUp = story("tries", async (canvas) => { await userEvent.click(canvas.getByRole("radio", { name: /Дать ещё одну/ })); await userEvent.click(canvas.getByRole("button", { name: "Отправить" })); expect(did.answer).toHaveBeenCalledWith({ option: "more" }); });
export const ByTheNewSteps = story("tries", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: /Продолжить по новым шагам/ })); await userEvent.click(await within(document.body).findByRole("button", { name: "Перейти на новые" })); expect(await canvas.findByRole("heading", { name: "Продолжится по новым шагам" })).toBeVisible(); });
export const ReviewToPublish = story("review", async (canvas) => { expect(canvas.getByText(/проверь пустой список/)).toBeVisible(); await userEvent.click(canvas.getByRole("button", { name: "Опубликовать" })); expect(did.act).toHaveBeenCalledWith("publish"); await waitFor(() => expect(canvas.getByRole("heading", { name: "Ревью опубликовано" })).toHaveFocus()); expect(canvas.queryByRole("button", { name: "Опубликовать" })).toBeNull(); });
export const Mentioned = story("mention", async (canvas) => { expect(canvas.getByRole("link", { name: /Открыть в Forgejo/ })).toBeVisible(); expect(canvas.queryByRole("textbox")).toBeNull(); await userEvent.click(canvas.getByRole("button", { name: "Прочитано" })); expect(did.act).toHaveBeenCalledWith("read"); });
export const Finding = story("finding", async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Завести задачу" })); expect(did.act).toHaveBeenCalledWith("file"); });
export const Epic = story("epic", async (canvas) => { expect(canvas.getByRole("link", { name: /Лендинг/ })).toHaveAttribute("href", "#/task/1522"); await userEvent.click(canvas.getByRole("button", { name: "Поставить весь эпик" })); expect(did.act).toHaveBeenCalledWith("queue"); expect(await canvas.findByRole("heading", { name: "Эпик в очереди" })).toBeVisible(); });
export const OnAPhone: StoryObj = { ...story("ask", async (canvas) => {
  // the answer is in sight before anything is scrolled, above the bar of the sections
  const box = canvas.getByRole("button", { name: "Выбери ответ" }).getBoundingClientRect();
  expect(box.bottom).toBeLessThan(canvas.getByRole("navigation").getBoundingClientRect().top);
}), globals: { viewport: { value: "phone" } } };
export const English: StoryObj = { ...story("merge"), globals: { language: "en" }, play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
