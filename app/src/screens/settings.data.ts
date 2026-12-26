// What the stories of the projects, the settings, the report and the notifications show. All of it is made up, but for the names of the tasks.
import type { Section, Value } from "../parts/Form";
import { fieldsOf, type Seen } from "../words/fields";
import type { Language } from "../words";
import type { Bar, Period, ReportData } from "./Report";
import type { Found, Notice } from "./Settings";

export type Page = "project" | "work" | "code" | "tracker" | "languages" | "settings" | "look" | "notices" | "machines" | "access" | "engine";
const pick = (language: Language) => (en: string, ru: string) => (language === "ru" ? ru : en);

export const valuesOf = (language: Language): Record<string, Value> => ({
  mode: "always", hours: "09:00 – 21:00", parallel: 3, merge: "me", push: "me", corrections: "self", review: "me", reply: "me", file: "self", questions: "helper", always: ["money", "keys"],
  queue: true, others: true, remarks: true, left: false, mentions: true, findings: "look",
  base: "main", how: "merge", epic: "one", fresh: true, where: "both", command: "npm test", live: true, statuses: "ready, working, done", hook: true, mirror: false, tasks: language, prs: "en", owner: language,
  theme: "kochet", light: "clock", size: "usual", dense: "airy", font: "onest", language, firstPhone: "tasks", firstComputer: "tasks",
  telegram: true, what: ["questions", "merges", "tries", "stands"], quiet: "23:00 – 08:00", digest: "09:00", internet: false, update: true,
});

export function pageOf(page: Page, values: Record<string, Value>, seen: Seen & { telegram?: boolean }): { title: string; text?: string; back?: { label: string; href: string }; tab?: "projects"; sections: Section[] } {
  const say = pick(seen.language), fields = fieldsOf(seen), name = say("My site", "Мой сайт");
  const inProject = { tab: "projects" as const, text: name, back: { label: name, href: "#/projects/site" } };
  const inSettings = { back: { label: say("Settings", "Настройки"), href: "#/settings" } };
  const on = ["queue", "others", "remarks", "left"].filter((one) => values[one]).length;
  const own = values.where !== "host";
  const spoken = (id: string) => (values[id] === "ru" ? say("Russian", "русский") : say("English", "английский"));
  const mode = values.mode === "always" ? say("Works always", "Работает всегда") : values.mode === "hours" ? say(`Works ${values.hours}`, `Работает ${values.hours}`) : say("On pause", "На паузе");
  const telegram = seen.telegram !== false;
  const pages: Record<Page, () => ReturnType<typeof pageOf>> = {
    project: () => ({ tab: "projects", title: name, text: mode, back: { label: say("Projects", "Проекты"), href: "#/projects" }, sections: fields.project("site", {
      code: `${values.base}, ${own ? values.command : "Forgejo"}`, tracker: "Forgejo", busy: say(`${on} of 4 are on`, `Включено ${on} из 4`), languages: say(`Tasks: ${spoken("tasks")}, questions: ${spoken("owner")}`, `Задачи: ${spoken("tasks")}, вопросы: ${spoken("owner")}`), hours: values.mode === "hours" }) }),
    work: () => ({ ...inProject, title: say("What the agents take", "Чем заняты агенты"), sections: fields.work() }),
    code: () => ({ ...inProject, title: say("Branch and checks", "Ветка и проверки"), sections: fields.code(own) }),
    tracker: () => ({ ...inProject, title: say("Tracker", "Трекер"), sections: fields.tracker("Forgejo") }),
    languages: () => ({ ...inProject, title: say("Languages", "Языки"), sections: fields.languages() }),
    settings: () => ({ title: say("Settings", "Настройки"), sections: fields.settings({ telegram: telegram && values.telegram ? say("They come to Telegram", "Приходят в Telegram") : say("Only in the app", "Только в приложении"), machines: say("One machine", "Одна машина"), access: values.internet ? say("Open from the internet", "Открыто из интернета") : say("Only on this computer", "Только на этом компьютере") }) }),
    look: () => ({ ...inSettings, title: say("Look", "Вид"), sections: fields.look() }),
    notices: () => ({ ...inSettings, title: say("Notifications", "Уведомления"), sections: fields.notices(telegram) }),
    machines: () => ({ ...inSettings, title: say("Machines", "Машины"), sections: fields.machines([{ id: "this", name: say("This server", "Этот сервер"), text: say("The main one, 2 agents", "Главная, агентов: 2") }]) }),
    access: () => ({ ...inSettings, title: say("Access", "Доступ"), sections: fields.access() }),
    engine: () => ({ ...inSettings, title: say("Engine", "Движок"), text: say("Works", "Работает"), sections: fields.engine(say("25 December", "25 декабря"), say("None", "Нет")) }),
  };
  return pages[page]();
}

export const projectsOf = (language: Language) => {
  const say = pick(language);
  return [{ id: "vataga", name: "vataga", text: say("Works always, GitHub", "Работает всегда, GitHub"), busy: say("2 at work", "2 в работе") }, { id: "site", name: say("My site", "Мой сайт"), text: say("Works 09:00 – 21:00, Forgejo", "Работает 09:00 – 21:00, Forgejo") }];
};

export const flowOf = (language: Language): { title: string; text?: string }[] => {
  const say = pick(language);
  return [
    { title: say("Take the task and begin a branch", "Взять задачу и завести ветку") }, { title: say("An agent writes", "Агент пишет"), text: say("by the steps of the plan, with the tests after each", "по шагам плана, после каждого проходят тесты") },
    { title: say("The reviewer checks", "Ревьюер проверяет"), text: say("with remarks it goes back to the author, up to three times", "с замечаниями возвращает автору, до трёх раз") }, { title: say("Bring it together with the main branch", "Свести с основной веткой"), text: say("a conflict is solved by the author and seen by the reviewer", "если конфликт, его решает автор и снова смотрит ревьюер") },
    { title: say("Run the checks", "Прогнать проверки"), text: say("when they fail, the task goes back to the author", "упали – задача возвращается автору") }, { title: say("Open a PR", "Открыть PR") }, { title: say("Live check", "Живая проверка"), text: say("only tasks with the label qa: an agent opens the app", "только у задач с меткой qa: агент открывает приложение") },
    { title: say("Ask you about the merge", "Спросить тебя о слиянии"), text: say("when the project is set so", "если так настроено в проекте") }, { title: say("Merge, close the task, clean up", "Слить, закрыть задачу, убрать за собой") },
  ];
};

/** Every row of every page, with where it stands: a new setting is found without a word more. */
export function allSettings(language: Language): Found[] {
  const seen = { language, phone: false }, values = { ...valuesOf(language), mode: "hours" }, say = pick(language);
  const pages: [Page, string][] = [["project", "#/projects/site"], ["work", "#/projects/site/work"], ["code", "#/projects/site/code"], ["tracker", "#/projects/site/tracker"], ["languages", "#/projects/site/languages"], ["look", "#/settings/look"], ["notices", "#/settings/notices"], ["machines", "#/settings/machines"], ["access", "#/settings/access"], ["engine", "#/settings/engine"]];
  const ofPages = pages.flatMap(([page, href]) => { const { title, sections } = pageOf(page, values, seen); return sections.flatMap((section) => section.rows.filter((row) => row.kind !== "link").map((row) => ({ id: `${page}.${row.id}`, label: row.label, place: page === "project" || section.title === title ? title : `${title}, ${section.title}`, href, also: row.detail }))); });
  return [...ofPages, { id: "parallel", label: say("Agents at once", "Агентов сразу"), place: say("Agents", "Агенты"), href: "#/agents" }, { id: "spare", label: say("Spare of a subscription", "Запас подписки"), place: say("Subscriptions and limits", "Подписки и лимиты"), href: "#/agents/models", also: say("limit", "лимит") }];
}

export function reportOf(period: Period, language: Language): ReportData {
  const say = pick(language);
  const bars = (rows: [string, number, string?][], unit = ""): Bar[] => { const most = unit ? 100 : Math.max(...rows.map((one) => one[1])); return rows.map(([label, n, text]) => ({ label, value: `${n}${unit}`, share: n / most, text })); };
  const base: ReportData = { title: "", period, earlier: true, later: false, held: [], days: [], merged: 0, writers: [], helped: [], dear: [], runs: [] };
  if (period === "day") return { ...base, title: say("6 tasks today", "6 задач сегодня"), merged: 6 };
  const week: ReportData = {
    ...base, title: say("96 tasks in a week", "96 задач за неделю"), text: say("A task usually takes 2 h 10 min", "Обычно задача занимает 2 ч 10 мин"), merged: 96,
    held: [{ label: say("The agents waited for your answers", "Агенты ждали твоих ответов"), value: say("9 hours", "9 часов"), text: say("14 questions", "14 вопросов") }, ...bars([[say("The reviewer returned the work", "Ревьюер вернул работу"), 120, say("A little more than once a task", "Чуть больше раза на задачу")], [say("The checks failed", "Упали проверки"), 84], [say("A conflict with the main branch", "Конфликт с основной веткой"), 30]])],
    heldText: say("54 works of 96 were accepted at the first try.", "С первого раза ревьюер принял 54 работы из 96."), days: ([["Mon", "Пн", 14], ["Tue", "Вт", 18], ["Wed", "Ср", 31], ["Thu", "Чт", 22], ["Fri", "Пт", 11]] as const).map(([en, ru, merged]) => ({ label: say(en, ru), merged })),
    writers: bars([[say("Claude, main", "Claude, основная"), 78], [say("Claude, second", "Claude, вторая"), 74], ["Codex", 61]], " %"), writes: say("Sonnet of 2 subscriptions", "Sonnet на 2 подписках"),
    helped: [{ id: "1336", title: say("Pushing a branch does not go round in circles", "Отправка ветки не ходит по кругу"), number: "#1336", href: "#/task/1336" }, { id: "1191", title: say("It is seen why the work of an agent broke off", "Видно, почему сорвалась работа агента"), number: "#1191", href: "#/task/1191" }],
    dear: bars([[say("Answers from the phone", "Ответы с телефона"), 9], [say("Work on a second machine", "Работа на второй машине"), 4]], " %"), runs: bars([[say("Reviewer", "Ревьюер"), 340], [say("Author", "Автор"), 310], [say("Helper", "Помощник"), 150], [say("Findings", "Разбор находок"), 60]]),
  };
  return period === "week" ? week : { ...week, title: say("December", "Декабрь"), text: say("312 tasks", "312 задач"), merged: 312, days: [["1–7", 71], ["8–14", 83], ["15–21", 62], ["22–28", 96]].map(([label, merged]) => ({ label: String(label), merged: Number(merged) })), heldText: undefined };
}

export function noticesOf(language: Language): { waits: Notice[]; told: Notice[] } {
  const say = pick(language);
  return {
    waits: [{ id: "1", status: "need", title: say("An agent asks: who adds a line to the test stand", "Агент спрашивает: кто добавит строку в тестовый стенд"), text: say("A task is not merged while its examples are off", "Не сливать задачу, пока её примеры выключены"), at: "15:54", href: "#/task/1526" }, { id: "2", status: "need", title: say("Can be merged", "Можно сливать"), text: say("Remove the test that held up the release", "Убрать тест, который задерживал выпуск"), at: "13:15", href: "#/task/1535" }],
    told: [{ id: "3", status: "done", title: say("Merged: what is finished is recorded first", "Слито: законченное записывается первым"), at: "13:46", href: "#/task/1496" }, { id: "4", status: "queue", title: say("Morning digest: the agents noticed 2 problems", "Утренняя сводка: агенты заметили 2 проблемы"), at: "09:00", href: "#/all/found" }, { id: "5", status: "done", title: say("The limits are read again, the work goes on", "Лимиты снова читаются, работа пошла"), at: "02:03", href: "#/agents/models" }, { id: "6", status: "failed", title: say("The limits could not be read, the agents took no tasks", "Не читались лимиты подписки, агенты не брали задачи"), at: "01:32", href: "#/agents/models" }],
  };
}
