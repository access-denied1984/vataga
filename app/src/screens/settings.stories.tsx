import { type ReactNode, useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Language } from "../words";
import type { Around } from "./Agents";
import { type Period, Report } from "./Report";
import { FindSetting, Flow, Notices, Projects, Settings, SignIn } from "./Settings";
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

const answers = (language: Language): Record<string, string> => language === "ru"
  ? { test: "Отправлено, проверь Telegram", look: "Это последняя версия", check: "Всё в порядке: доступы, инструменты, место на диске", restart: "Перезапущен, агенты работают", recheck: "Обе записи дошли до GitHub", updateMachine: "Обновится, когда закончит начатое" }
  : { test: "Sent, look into Telegram", look: "This is the newest version", check: "All is well: access, tools, room on the disk", restart: "Restarted, the agents work", recheck: "Both came to GitHub", updateMachine: "It is updated when the work under way ends" };
const Live = ({ show, language, phone = false, telegram, offlineSince, refuses }: { refuses?: boolean; show: Page; language: Language; phone?: boolean; telegram?: boolean; offlineSince?: string }) => {
  const [values, set] = useState(() => valuesOf(language));
  return <Settings {...pageOf(show, values, { language, phone, telegram })} values={values} around={{ ...around, offlineSince }} onChange={(id, value) => { if (refuses) return Promise.resolve({ ok: false as const, text: language === "ru" ? "Не сохранено: движок не ответил. Осталось как было, попробуй ещё раз." : "Not saved: the engine did not answer. It is as it was, try once more." }); set((all) => ({ ...all, [id]: value })); }} onAct={(id) => { acted(id); const text = answers(language)[id]; return text ? new Promise((done) => setTimeout(() => done({ text }), 60)) : undefined; }} />;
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
  const from = await page().findByLabelText("С"), to = page().getByLabelText("До");
  await userEvent.clear(from);
  expect(page().getByRole("button", { name: "Сохранить" })).toBeDisabled();
  await userEvent.type(from, "10:00");
  await userEvent.clear(to);
  await userEvent.type(to, "19:00{Enter}");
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
  for (const name of [/Слить готовый код/, /Вопросы агентов/, /Всегда спрашивать меня про/]) expect(canvas.queryByRole("button", { name })).toBeNull();   // what gives the agents more rights is changed on the computer
  expect(canvas.getByRole("button", { name: /Завести новую задачу/ })).toBeVisible();
}, { viewport: { value: "phone" } });
export const SavedAndPutBack = story((language) => <Live show="project" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Слить готовый код/ }));
  await userEvent.click(await page().findByRole("radio", { name: /^Сами/ }));
  await userEvent.click(page().getByRole("button", { name: "Готово" }));
  await closed();
  expect(canvas.getByRole("button", { name: /Слить готовый код/ })).toHaveTextContent("Сами");
  await userEvent.click(await canvas.findByRole("button", { name: "Вернуть" }));
  expect(canvas.getByRole("button", { name: /Слить готовый код/ })).toHaveTextContent("Спросить меня");
});
export const NotSaved = story((language) => <Live show="work" language={language} refuses />, async (canvas) => {
  const put = canvas.getByRole("switch", { name: /Отложенное/ });
  await userEvent.click(put);
  expect(await canvas.findByRole("alert")).toHaveTextContent("Не сохранено");
  expect(put).not.toBeChecked();
  expect(canvas.queryByText("Сохранено")).toBeNull();
});
export const TextNotSaved = story((language) => <Live show="code" language={language} refuses />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Основная ветка/ }));
  const field = await page().findByRole("textbox", { name: "Основная ветка" });
  await userEvent.clear(field);
  await userEvent.type(field, "release{Enter}");
  await waitFor(() => expect(page().getByText(/Не сохранено/)).toBeVisible());
  expect(field).toHaveValue("release");   // the sheet stays open with what was typed
  await userEvent.click(page().getByRole("button", { name: "Закрыть" }));
});
export const SettingsOfAMachine = story((language) => <Live show="machineRare" language={language} />, async (canvas) => expect(canvas.getByRole("heading", { level: 1, name: "Настройки машины «Ноутбук»" })).toBeVisible());
export const MachineOnAPhone = story((language) => <Live show="machine" language={language} phone />, async (canvas) => { expect(canvas.getByRole("switch", { name: "Мой сайт" })).toBeDisabled(); expect(canvas.queryByRole("button", { name: /Удалить машину/ })).toBeNull(); }, { viewport: { value: "phone" } });
export const NoConnection = story((language) => <Live show="project" language={language} offlineSince="15:54" />, async (canvas) => {
  expect(canvas.getByText(/Нет связи с движком/)).toBeVisible();
  expect(canvas.getByRole("button", { name: /Когда работать/ })).toBeDisabled();
  expect(canvas.getByRole("link", { name: /Ветка и проверки/ })).toBeVisible();
});
export const WhatAgentsTakeOnAPhone = story((language) => <Live show="work" language={language} phone />, async (canvas) => { expect(canvas.getByRole("switch", { name: /Задачи из очереди/ })).toBeDisabled(); expect(canvas.getByRole("switch", { name: /Показывать мне/ })).toBeEnabled(); }, { viewport: { value: "phone" } });
export const LanguagesOfAProject = story((language) => <Live show="languages" language={language} />);
export const OneMachine = story((language) => <Live show="machine" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("switch", { name: "Мой сайт" }));
  expect(canvas.getByRole("switch", { name: "Мой сайт" })).toBeChecked();
  await userEvent.click(canvas.getByRole("button", { name: "Обновить Сначала закончит то, что начала" }));
  expect(await canvas.findByText("Обновится, когда закончит начатое")).toBeVisible();
});
export const WritesWithoutAnAnswer = story((language) => <Live show="writes" language={language} />, async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: /Проверить ещё раз/ })); expect(await canvas.findByText("Обе записи дошли до GitHub")).toBeVisible(); });
export const RareSettings = story((language) => <Live show="rare" language={language} />, async (canvas) => {
  await userEvent.click(canvas.getByRole("button", { name: /Имя новой ветки/ }));
  const field = await page().findByRole("textbox", { name: "Имя новой ветки" });
  await userEvent.type(field, " x");
  expect(page().getByText("Git не допускает такое имя ветки")).toBeInTheDocument();
  expect(page().getByRole("button", { name: "Сохранить" })).toBeDisabled();
  await userEvent.click(page().getByRole("button", { name: "Закрыть" }));
});
export const SigningInFromAPhone = story((language) => <SignIn bot="https://t.me/example_bot" onTry={acted} failed={language === "ru" ? "Telegram не подтвердил, что это ты. Открой приложение кнопкой в своём боте." : "Telegram did not confirm that it is you. Open the app by the button in your bot."} />, undefined, { viewport: { value: "phone" } });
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
export const Notifying = story((language) => <Live show="notices" language={language} />, async (canvas) => { await userEvent.click(canvas.getByRole("button", { name: "Отправить пробное" })); expect(acted).toHaveBeenCalledWith("test"); expect(await canvas.findByText("Отправлено, проверь Telegram")).toBeVisible(); });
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
  for (const word of ["попытки", "api key", "webhook", "промпт", "интервал"]) { await userEvent.clear(canvas.getByRole("searchbox")); await userEvent.type(canvas.getByRole("searchbox"), word); expect(canvas.queryByText(/Ничего не нашлось/)).toBeNull(); }
  await userEvent.clear(canvas.getByRole("searchbox"));
  await userEvent.type(canvas.getByRole("searchbox"), "ыыы");
  expect(canvas.getByText(/Ничего не нашлось/)).toBeVisible();
  await userEvent.clear(canvas.getByRole("searchbox"));
});
export const Notifications = story((language) => <Notices {...noticesOf(language)} to={language === "ru" ? "Telegram, тихие часы, сводка" : "Telegram, quiet hours, digest"} around={around} />, async (canvas) => expect(canvas.getByRole("link", { name: /кто добавит строку/ })).toHaveAttribute("href", "#/task/1526"));
export const English: StoryObj = { ...story((language) => <Live show="project" language={language} />, undefined, { language: "en" }), play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
