import { type ReactNode, useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Language } from "../words";
import type { Around } from "./Agents";
import { type Period, Report } from "./Report";
import { FindSetting, Flow, Notices, Projects, Settings } from "./Settings";
import { allSettings, flowOf, noticesOf, type Page, pageOf, projectsOf, reportOf, valuesOf } from "./settings.data";

const acted = fn(), connected = fn();
const around: Around = { waiting: 2, notices: 2, paused: false, onPause: fn(), onAdd: fn() };
type Canvas = ReturnType<typeof within>;
const page = () => within(document.body);
const closed = () => waitFor(() => expect(page().queryByRole("dialog")).toBeNull());
const story = (show: (language: Language) => ReactNode, play: (canvas: Canvas, root: HTMLElement) => Promise<void> = async () => {}, globals?: StoryObj["globals"]): StoryObj => ({
  render: (_, context) => <div key={context.globals.language}>{show(context.globals.language)}</div>, globals,
  play: async ({ canvasElement, globals: now }) => { acted.mockClear(); connected.mockClear(); if (now.language === "ru") await play(within(canvasElement), canvasElement); },
});
export default { title: "3 Screens/Projects, report, settings", parameters: { screen: true } } satisfies Meta;

const Live = ({ show, language, phone = false, telegram }: { show: Page; language: Language; phone?: boolean; telegram?: boolean }) => {
  const [values, set] = useState(() => valuesOf(language));
  return <Settings {...pageOf(show, values, { language, phone, telegram })} values={values} around={around} onChange={(id, value) => set({ ...values, [id]: value })} onAct={acted} />;
};
const LiveReport = ({ language }: { language: Language }) => { const [period, set] = useState<Period>("week"); return <Report data={reportOf(period, language)} around={around} onPeriod={set} onMove={acted} />; };
const back = (language: Language) => ({ label: language === "ru" ? "Настройки" : "Settings", href: "#/settings" });

export const AllProjects = story((language) => <Projects projects={projectsOf(language)} around={around} onConnect={connected} />, async (canvas) => {
  expect(canvas.getByRole("link", { name: /Мой сайт/ })).toHaveAttribute("href", "#/projects/site");
  await userEvent.click(canvas.getByRole("button", { name: "Подключить проект" }));
  expect(connected).toHaveBeenCalledTimes(1);
});
export const NoProject = story(() => <Projects projects={[]} around={{ ...around, waiting: 0, notices: 0 }} onConnect={connected} />);
export const OneProject = story((language) => <Live show="project" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Когда работать/ }));
  await userEvent.click(await page().findByRole("radio", { name: "По часам" }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: /^Часы/ }));
  const field = await page().findByRole("textbox", { name: "Часы" });
  await userEvent.clear(field);
  await userEvent.type(field, "10:00 – 19:00");
  await userEvent.click(page().getByRole("button", { name: "Сохранить" }));
  expect(await canvas.findByText("Работает 10:00 – 19:00")).toBeVisible();
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: /Всегда спрашивать меня про/ }));
  await userEvent.click(await page().findByRole("switch", { name: /Смысл продукта/ }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  expect(await canvas.findByText("Деньги, Ключи и доступы, Смысл продукта")).toBeVisible();
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: /Отключить проект/ }));
  await userEvent.click(await page().findByRole("button", { name: "Оставить как есть" }));
  expect(acted).not.toHaveBeenCalled();
  await closed();
  await userEvent.click(canvas.getByRole("button", { name: /Отключить проект/ }));
  await userEvent.click(await page().findByRole("button", { name: "Отключить" }));
  expect(acted).toHaveBeenCalledWith("disconnect");
});
export const ProjectOnAPhone = story((language) => <Live show="project" language={language} phone />, async (canvas) => {
  expect(canvas.queryByRole("button", { name: /Слить готовый код/ })).toBeNull();   // what gives the agents more rights is changed on the computer
  expect(canvas.getByRole("button", { name: /Завести новую задачу/ })).toBeVisible();
}, { viewport: { value: "phone" } });
export const WhatAgentsTake = story((language) => <Live show="work" language={language} />, async (canvas) => { const put = canvas.getByRole("switch", { name: /Отложенное/ }); await userEvent.click(put); expect(put).toBeChecked(); });
export const BranchAndChecks = story((language) => <Live show="code" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Где идут проверки/ }));
  await userEvent.click(await page().findByRole("radio", { name: /В трекере кода/ }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  await closed();
  expect(canvas.queryByRole("button", { name: /Команда проверки/ })).toBeNull();
});
export const Tracker = story((language) => <Live show="tracker" language={language} />);
export const HowATaskGoes = story((language) => <Flow steps={flowOf(language)} project={projectsOf(language)[1].name} back={{ label: projectsOf(language)[1].name, href: "#/projects/site" }} around={around} />, async (canvas) => expect(canvas.getAllByRole("listitem")).toHaveLength(9));
export const TheReport = story((language) => <LiveReport language={language} />, async (canvas) => {
  expect(canvas.getByRole("heading", { level: 1, name: "96 задач за неделю" })).toBeVisible();
  expect(canvas.getByRole("button", { name: "Позже" })).toBeDisabled();
  await userEvent.click(canvas.getByRole("radio", { name: "День" }));
  expect(await canvas.findByRole("heading", { level: 1, name: "6 задач сегодня" })).toBeVisible();
  await userEvent.click(canvas.getByRole("radio", { name: "Неделя" }));
  expect(await canvas.findByText("Что задерживало")).toBeVisible();
});
export const AllSettings = story((language) => <Live show="settings" language={language} />);
export const Look = story((language) => <Live show="look" language={language} />);
export const Notifying = story((language) => <Live show="notices" language={language} />, async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Отправить пробное" })); expect(acted).toHaveBeenCalledWith("test"); });
export const TelegramIsNotConnected = story((language) => <Live show="notices" language={language} telegram={false} />, async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: /Подключить Telegram/ })); expect(acted).toHaveBeenCalledWith("connect"); });
export const NotifyingOnAPhone = story((language) => <Live show="notices" language={language} phone />, undefined, { viewport: { value: "phone" } });
export const Machines = story((language) => <Live show="machines" language={language} />);
export const Access = story((language) => <Live show="access" language={language} />);
export const Engine = story((language) => <Live show="engine" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Перезапустить/ }));
  expect(acted).not.toHaveBeenCalled();
  await userEvent.click(await page().findByRole("button", { name: "Перезапустить" }));
  expect(acted).toHaveBeenCalledWith("restart");
});
export const FindASetting = story((language) => <FindSetting all={allSettings(language)} back={back(language)} around={around} />, async (canvas) => {
  await userEvent.type(canvas.getByRole("searchbox"), "тихие");
  expect(canvas.getByRole("link", { name: /Тихие часы.*Уведомления/ })).toHaveAttribute("href", "#/settings/notices");
  expect(canvas.getByRole("status")).toHaveTextContent("Нашлось: 1");
  await userEvent.clear(canvas.getByRole("searchbox"));
  await userEvent.type(canvas.getByRole("searchbox"), "ыыы");
  expect(canvas.getByText(/Ничего не нашлось/)).toBeVisible();
  await userEvent.clear(canvas.getByRole("searchbox"));
});
export const Notifications = story((language) => <Notices {...noticesOf(language)} to={language === "ru" ? "Telegram, тихие часы, сводка" : "Telegram, quiet hours, digest"} around={around} />, async (canvas) => expect(canvas.getByRole("link", { name: /кто добавит строку/ })).toHaveAttribute("href", "#/task/1526"));
export const English: StoryObj = { ...story((language) => <Live show="project" language={language} />, undefined, { language: "en" }), play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
