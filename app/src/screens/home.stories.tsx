import { useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Language } from "../words";
import { Home } from "./Home";
import { homeOf, type State } from "./home.data";

const added = fn();
const solved = fn();

/** The screen with a memory of its own: what is pressed here changes what is shown, as it will with the engine. */
function Live({ state, language }: { state: State; language: Language }) {
  const [data, set] = useState(() => homeOf(state, language));
  return (
    <Home
      data={data} onAdd={added} onProblem={solved} onProject={(project) => set({ ...data, project })} onAgents={(agents) => set({ ...data, agents })} onPause={(paused) => set({ ...data, paused })}
      onRemove={(id) => set({ ...data, queue: data.queue.filter((one) => one.id !== id) })} onOrder={(ids) => set({ ...data, queue: ids.map((id) => data.queue.find((one) => one.id === id)!) })}
    />
  );
}
const story = (state: State, play: (canvas: ReturnType<typeof within>, root: HTMLElement) => Promise<void>): StoryObj => ({
  render: (_, { globals }) => <Live key={globals.language} state={state} language={globals.language} />,
  // the checks are written in Russian words; in another language, chosen in the toolbar, the screen is only shown
  play: async ({ canvasElement, globals }) => { if (globals.language === "ru") await play(within(canvasElement), canvasElement); },
});
const title = (canvas: ReturnType<typeof within>) => canvas.getByRole("heading", { level: 1 }).textContent;
const page = () => within(document.body);

export default { title: "3 Screens/Tasks", parameters: { screen: true } } satisfies Meta;

export const NeedsYou = story("need", async (canvas) => {
  expect(title(canvas)).toBe("Нужен ты");
  expect(canvas.getByText("2 решения ждут тебя")).toBeVisible();
  expect(canvas.getByRole("link", { name: /Убрать тест/ })).toHaveAttribute("href", "#/task/1535");
  await userEvent.click(canvas.getByRole("button", { name: /Больше агентов/ }));
  await waitFor(() => expect(canvas.getByRole("textbox", { name: "Агентов сразу" })).toHaveValue("5"));
});
export const GoesWell = story("run", async (canvas) => expect(title(canvas)).toBe("Работа идёт"));
export const OnAPhone: StoryObj = { ...story("many", async (canvas, root) => {
  // the sections are at the bottom, and the list runs under them
  const report = canvas.getByRole("link", { name: "Отчёт" }).getBoundingClientRect();
  expect(innerWidth).toBe(412);
  expect(report.bottom).toBeGreaterThan(innerHeight - 40);
  expect(root.querySelector(".sections")!.contains(document.elementFromPoint(report.x + report.width / 2, report.bottom - 8))).toBe(true);
}), globals: { viewport: { value: "phone" } } };
export const PauseAsks = story("run", async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Пауза" }));
  expect(await page().findByText("Сейчас работают 2 агента.")).toBeVisible();
  await userEvent.click(page().getByRole("button", { name: /Прервать сейчас/ }));
  await waitFor(() => expect(title(canvas)).toBe("Пауза"));
  expect(canvas.getByRole("link", { name: /Прервано/ })).toBeVisible();
  await userEvent.click(canvas.getByRole("button", { name: "Продолжить" }));
  await waitFor(() => expect(title(canvas)).toBe("Работа идёт"));
});
export const Many = story("many", async (canvas, root) => {
  expect(canvas.getByRole("link", { name: "Ещё 2" })).toHaveAttribute("href", "#/all/need");
  await userEvent.click(canvas.getByRole("button", { name: /Передвинуть: Мелкие правки/ }));
  await userEvent.click(await page().findByRole("menuitem", { name: "Сделать первой" }));
  await waitFor(() => expect([...root.querySelectorAll(".queue .number")].map((one) => one.textContent)).toEqual(["#1537", "#1528", "#1542"]));
});
export const StandsStill = story("stopped", async (canvas) => {
  solved.mockClear();
  expect(title(canvas)).toBe("Работа стоит");
  await userEvent.click(canvas.getByRole("button", { name: "Войти заново" }));
  expect(solved).toHaveBeenCalledWith("sign-in");
});
export const Paused = story("paused", async (canvas) => expect(canvas.getByRole("button", { name: "Продолжить" })).toBeVisible());
export const NoConnection = story("offline", async (canvas) => {
  expect(title(canvas)).toBe("Нет связи");
  expect(canvas.getByRole("button", { name: "Пауза" })).toBeDisabled();
  expect(canvas.queryByRole("button", { name: /Передвинуть/ })).toBeNull();
});
export const AllDone = story("done", async (canvas) => {
  added.mockClear();
  expect(canvas.getByText(/Пусто/)).toBeVisible();
  await userEvent.click(canvas.getAllByRole("button", { name: "Добавить задачу" })[1]);
  expect(added).toHaveBeenCalledTimes(1);
});
export const English: StoryObj = { ...NeedsYou, globals: { language: "en" }, play: async ({ canvasElement }) => {
  expect(title(within(canvasElement))).toBe("You are needed");
  expect(canvasElement.textContent).not.toMatch(/[а-яё]/i);
} };
