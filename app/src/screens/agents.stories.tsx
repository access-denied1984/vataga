import { type ReactNode, useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Language } from "../words";
import { visible } from "./stories";
import { Agent, Agents, type Around, Model, Models, Role, type RoleData, type RoleModel, Roles } from "./Agents";
import { agentOf, agentsOf, roleOf, rolesOf, settled, sourceOf, sourcesOf } from "./agents.data";

const did = { stop: fn(), leave: fn(), signIn: fn() };
const around: Around = { waiting: 2, notices: 2, paused: false, onPause: fn(), onAdd: fn() };
type Canvas = ReturnType<typeof within>;
const page = () => within(document.body);
const closed = () => waitFor(() => expect(page().queryByRole("dialog")).toBeNull());
const story = (show: (language: Language) => ReactNode, play: (canvas: Canvas, root: HTMLElement) => Promise<void> = async () => {}, globals?: StoryObj["globals"]): StoryObj => ({
  render: (_, context) => <div key={context.globals.language}>{show(context.globals.language)}</div>, globals,
  play: async ({ canvasElement, globals: now }) => { Object.values(did).forEach((one) => one.mockClear()); if (now.language === "ru") await play(within(canvasElement), canvasElement); },
});
export default { title: "3 Screens/Agents and roles", parameters: { screen: true } } satisfies Meta;

const LiveAgents = ({ language }: { language: Language }) => { const [data, set] = useState(() => agentsOf(language)); return <Agents data={data} around={around} onParallel={(parallel) => set({ ...data, parallel })} />; };
const LiveAgent = ({ language, state }: { language: Language; state: "works" | "done" }) => {
  const [data, set] = useState(() => agentOf(state, language));
  const ru = language === "ru";
  const turn = { label: ru ? "Сделать уточнением к задаче" : "Make it a remark on the task" };
  return <Agent data={data} around={around} onStop={did.stop} onSay={(text) => set({ ...data, talk: [...data.talk, { id: String(data.talk.length + 1), text, state: ru ? "отправлено" : "sent", turn }] })}
    onTurn={(id) => set({ ...data, talk: data.talk.map((one) => (one.id === id ? { ...one, turn: { done: ru ? "Добавлено в уточнения к задаче" : "Added to the remarks on the task" } } : one)) })} />;
};
const LiveRole = ({ language, first = "left", onlyRead }: { language: Language; first?: "left" | "list"; onlyRead?: boolean }) => {
  const [data, keep] = useState(() => settled({ ...roleOf(language), first, onlyRead }, language));
  const set = (change: Partial<RoleData>) => keep(settled({ ...data, ...change }, language));
  const made = (id: string): RoleModel => { const [, from, left] = /^(.*), (.*)$/.exec(roleOf(language).offers.find((one) => one.id === id)!.detail!)!; return { id, title: id.split("|")[1], from, fromHref: `#/agents/model/${id.split("|")[0]}`, left, when: "any" }; };
  const { models } = data;
  return <Role data={data} around={around} onOwn={(own) => set({ own })} onSkill={(id, on) => set({ skills: data.skills.map((one) => (one.id === id ? { ...one, on } : one)) })} onFirst={(next) => set({ first: next })}
    onOrder={(ids) => set({ models: ids.map((id) => models.find((one) => one.id === id)!) })} onWhen={(id, when) => set({ models: models.map((one) => (one.id === id ? { ...one, when } : one)) })}
    onAddModel={(id) => set({ models: [...models, made(id)] })} onReplaceModel={(id, offer) => set({ models: models.map((one) => (one.id === id ? { ...made(offer), when: one.when } : one)) })}
    onRemoveModel={(id) => set({ models: models.filter((one) => one.id !== id) })} onReturnModel={(model, at) => set({ models: [...models.slice(0, at), model, ...models.slice(at)] })} onEffort={(effort) => set({ effort })} onTries={(tries) => set({ tries })} />;
};
const LiveModel = ({ language, bad }: { language: Language; bad?: boolean }) => {
  const [data, set] = useState(() => sourceOf(language, bad));
  return <Model data={data} around={around} onSpare={(spare) => set({ ...data, spare })} onPause={(pause) => set({ ...data, pause })} onSignIn={did.signIn} onWithout={fn()} onDisconnect={did.leave} onOffer={(name) => set({ ...data, offers: [...data.offers, name] })} />;
};

export const AtWork = story((language) => <LiveAgents language={language} />, async (canvas) => {
  expect(canvas.getByText("Работают 2 из 4")).toBeVisible();
  expect(canvas.getByRole("link", { name: /Повреждённый журнал/ })).toHaveAttribute("href", "#/agent/1529/author");
});
export const Nobody = story((language) => <Agents data={{ ...agentsOf(language), working: [] }} around={around} onParallel={fn()} />);
export const AgentWorks = story((language) => <LiveAgent language={language} state="works" />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Сделать уточнением к задаче" }));
  await waitFor(() => expect(canvas.getByText("Добавлено в уточнения к задаче")).toHaveFocus());
  await userEvent.type(canvas.getByRole("textbox", { name: "Сообщение агенту" }), "Долго ещё?");
  await userEvent.click(canvas.getByRole("button", { name: "Отправить" }));
  expect(await canvas.findByText("Долго ещё?")).toBeVisible();
  expect(canvas.getByRole("textbox", { name: "Сообщение агенту" })).toHaveFocus();
  await userEvent.click(canvas.getByRole("button", { name: /Остановить задачу/ }));
  await userEvent.click(await page().findByRole("button", { name: "Остановить" }));
  expect(did.stop).toHaveBeenCalledTimes(1);
});
export const AgentHasEnded = story((language) => <LiveAgent language={language} state="done" />, async (canvas) => expect(canvas.queryByRole("button", { name: /Остановить/ })).toBeNull());
export const AllRoles = story((language) => <Roles roles={rolesOf(language)} around={around} />, async (canvas) => expect(canvas.getAllByRole("link", { name: /Sonnet/ })).toHaveLength(8));
export const OneRole = story((language) => <LiveRole language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Добавить модель" }));
  expect(await page().findByRole("radio", { name: /Sonnet.*основная: уже в этой роли/ })).toBeDisabled();
  await userEvent.click(page().getByRole("radio", { name: /Opus.*основная/ }));
  await userEvent.keyboard("{ArrowDown}{ArrowUp}");   // the arrows only choose
  expect(page().getByRole("radio", { name: /Opus.*основная/ })).toBeChecked();
  await userEvent.click(page().getByRole("button", { name: "Добавить" }));
  await userEvent.click(await page().findByRole("radio", { name: /После двух возвратов/ }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  expect(await canvas.findByRole("button", { name: /^Opus.*Claude, основная, на неделю осталось 76 %.*После двух возвратов/ })).toBeVisible();
  await closed();
  const own = () => page().findByRole("textbox", { name: "Добавить от себя" });
  await userEvent.click(canvas.getByRole("button", { name: /Добавить от себя/ }));
  await userEvent.type(await own(), "Без новых настроек");
  await userEvent.keyboard("{Escape}");
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: /Добавить от себя/ }));
  expect(await own()).toHaveValue("Без новых настроек");
  await userEvent.click(page().getByRole("button", { name: "Сохранить" }));
  expect(await canvas.findByText("Без новых настроек")).toBeVisible();
  expect(canvas.getByText(/Сначала напиши тест/)).toBeVisible();
});
export const ModelTakenOutAndBack = story((language) => <LiveRole language={language} />, async (canvas) => {
  const rows = () => canvas.getAllByRole("button", { name: /^(Sonnet|Terra)/ });
  await userEvent.click(rows()[0]);
  await userEvent.click(await page().findByRole("button", { name: "Убрать из роли" }));
  await waitFor(() => expect(rows()).toHaveLength(1));
  expect(rows()[0]).toHaveTextContent("Возьмётся следующей");
  await waitFor(() => expect(rows()[0]).toHaveFocus());
  await userEvent.click(rows()[0]);
  await page().findByRole("dialog");
  expect(page().queryByRole("button", { name: "Убрать из роли" })).toBeNull();   // the last one stays
  await userEvent.click(page().getByRole("button", { name: "Заменить модель" }));
  await userEvent.click(await page().findByRole("radio", { name: /Terra/ }));
  await userEvent.click(page().getByRole("button", { name: "Заменить" }));
  await userEvent.click(await page().findByRole("button", { name: "Готово" }));
  await closed();
  await userEvent.click(await canvas.findByRole("button", { name: "Вернуть" }));
  await waitFor(() => expect(rows().map((one: HTMLElement) => one.textContent!.slice(0, 6))).toEqual(["Sonnet", "TerraC"]));
});
export const RoleInMyOrder = story((language) => <LiveRole language={language} first="list" />, async (canvas, root) => {
  await userEvent.click(canvas.getByRole("button", { name: "Передвинуть: Sonnet, Claude, вторая" }));
  await userEvent.click(await page().findByRole("menuitem", { name: "Выше" }));
  await waitFor(() => expect(root.querySelector(".queue .row")).toHaveTextContent(/Claude, вторая.*Возьмётся следующей/));
});
export const RoleOnAPhone = story((language) => <LiveRole language={language} onlyRead />, async () => {}, { viewport: { value: "phone" } });
export const Subscriptions = story((language) => <Models sources={sourcesOf(language)} around={around} onConnect={fn()} />, async (canvas) => expect(canvas.getAllByRole("meter", { name: "Неделя" })).toHaveLength(3));
export const OneSubscription = story((language) => <LiveModel language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Пауза Работает/ }));
  await userEvent.click(await page().findByRole("radio", { name: "До завтра" }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  expect(await canvas.findByRole("button", { name: /До завтра/ })).toBeVisible();
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: "Отключить" }));
  await visible(await page().findByText(/Она уйдёт из 6 ролей/));
  await userEvent.click(page().getByRole("button", { name: "Оставить" }));
  expect(did.leave).not.toHaveBeenCalled();
});
export const LocalModelHeld = story((language) => { const ru = language === "ru"; return <Model around={around} onSpare={fn()} onPause={fn()} onSignIn={fn()} onWithout={fn()} onDisconnect={fn()} onOffer={fn()} onRelease={did.signIn} onStopRuns={did.stop}
  data={{ ...sourceOf(language), id: "local", name: ru ? "Ноутбук" : "Laptop", kind: ru ? "Локальная модель" : "Local model", limits: [], spare: undefined, resets: undefined, canSignIn: false, roles: [], offers: ["Qwen4 35B"], held: ru ? "Модель отказала три раза подряд" : "The model refused three times in a row", runs: 2 }} />; }, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: "Открыть снова" }));
  expect(did.signIn).toHaveBeenCalledTimes(1);
  await userEvent.click(canvas.getByRole("button", { name: /Остановить агентов на ней/ }));
  expect(did.stop).not.toHaveBeenCalled();
  await userEvent.click(await page().findByRole("button", { name: "Остановить" }));
  expect(did.stop).toHaveBeenCalledTimes(1);
});
export const LimitsNotRead = story((language) => <LiveModel language={language} bad />, async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Войти заново" })); expect(did.signIn).toHaveBeenCalledTimes(1); });
export const English: StoryObj = { ...story((language) => <LiveRole language={language} />, undefined, { language: "en" }), play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
