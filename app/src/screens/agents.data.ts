// What the stories of the agents show. The subscriptions, their limits and the talk are made up; the roles are those vataga ships, told in short.
import type { Language } from "../words";
import type { AgentData, AgentsData, RoleData, Source, SourceData } from "./Agents";

const pick = (language: Language) => (en: string, ru: string) => (language === "ru" ? ru : en);

export const agentsOf = (language: Language): AgentsData => {
  const say = pick(language);
  return { parallel: 4, note: { text: say("Codex: 29 % left for the week", "Codex: на неделю осталось 29 %") }, working: [
    { id: "1529/author", task: say("A damaged journal of one task does not stop the others", "Повреждённый журнал одной задачи не останавливает другие"), now: say("Claude writes the code: a test of the damaged journal", "Claude пишет код: тест на повреждённый журнал") },
    { id: "1527/reviewer", task: say("A finding becomes a task only with a failed test", "Находка становится задачей, только если есть упавший тест"), now: say("Codex checks the code: reads the changes", "Codex проверяет код: читает изменения") },
  ] };
};

export const agentOf = (state: "works" | "done", language: Language): AgentData => {
  const say = pick(language);
  const steps = [
    { id: "1", title: say("Read the task and the code around it", "Прочитал задачу и код вокруг неё") }, { id: "2", title: say("Wrote a test and saw it fail", "Написал тест и увидел, что он падает"), detail: "tests/test_journal.py" },
    { id: "3", title: say("Changed the reading of the journal", "Изменил чтение журнала"), detail: "journal.py" }, { id: "4", title: say("Runs the tests", "Запускает тесты") },
  ];
  const base = { task: say("A damaged journal of one task does not stop the others, #1529", "Повреждённый журнал одной задачи не останавливает другие, #1529"), taskHref: "#/task/1529", role: say("Author", "Автор"), roleHref: "#/agents/role/author" };
  return state === "works"
    ? { ...base, name: say("Claude writes the code", "Claude пишет код"), now: say("Runs the tests", "Запускает тесты"), steps, talk: [
        { id: "1", text: say("Why not mend the journal?", "Почему не починить сам журнал?"), state: say("read at 15:40", "прочитано в 15:40"), turn: { label: say("Make it a remark on the task", "Сделать уточнением к задаче") } },
        { id: "2", by: "Claude", text: say("What was in the damaged line is not known, so there is nothing to mend it from. I skip it and tell you.", "Что было в повреждённой строке, неизвестно, чинить её не из чего. Я её пропускаю и сообщаю тебе.") },
      ] }
    : { ...base, name: say("Claude wrote the code", "Claude писал код"), waits: say("The task waits for the merge", "Задача ждёт слияния"), steps: steps.slice(0, 3), talk: [], result: { title: say("The work is ready", "Работа готова"), text: say("The other tasks go on, and one notice tells of the damaged journal.", "Остальные задачи продолжают работать, а о повреждённом журнале приходит одно уведомление.") } };
};

export const rolesOf = (language: Language) => {
  const say = pick(language);
  const two = say("Sonnet of 2 subscriptions", "Sonnet на 2 подписках"), three = `${two}, Terra`;
  return [
    ["author", say("Author", "Автор"), say("Writes the code and its tests", "Пишет код и тесты к нему"), two], ["reviewer", say("Reviewer", "Ревьюер"), say("Checks the work of the author", "Проверяет работу автора"), three],
    ["helper", say("Helper", "Помощник"), say("Answers the agents for you when it can", "Отвечает агентам вместо тебя, когда может"), two], ["fixer", say("Corrections of a PR", "Правки по PR"), say("Answers the remarks of people on a pull request", "Отвечает на замечания людей к pull request"), three],
    ["triage", say("Findings", "Разбор находок"), say("Checks whether what an agent noticed is a real problem", "Проверяет, настоящая ли проблема, которую заметил агент"), three], ["qa", say("Live check", "Живая проверка"), say("Goes through the app as a person does", "Проходит приложение, как человек"), three],
    ["splitter", say("Put off", "Отложенное"), say("Files tasks of what was left out", "Заводит задачи из того, что не вошло в работу"), three], ["reviews", say("Reviews of others", "Ревью чужих PR"), say("Prepares a draft, you publish it", "Готовит черновик, публикуешь ты"), three],
  ].map(([id, name, text, models]) => ({ id, name, text, models }));
};

export const roleOf = (language: Language): RoleData => {
  const say = pick(language);
  const main = say("Claude, main", "Claude, основная"), second = say("Claude, second", "Claude, вторая");
  const left = (n: number) => say(`${n} % left for the week`, `на неделю осталось ${n} %`);
  return {
    name: say("Author", "Автор"), text: say("Writes the code and its tests", "Пишет код и тесты к нему"), own: "", effort: "usual", tries: 3, first: "left",
    does: [say("Do the whole task, in a folder of your own.", "Сделай задачу целиком, в своей папке."), say("Write a test first and see it fail. Then the code.", "Сначала напиши тест и убедись, что он падает. Потом код."), say("Do not change the tests to make them pass.", "Не меняй тесты, чтобы они прошли."), say("When the terms of the task have to change, ask the owner.", "Если условия задачи нужно изменить, спроси владельца.")],
    skills: [{ id: "test", name: say("Test first", "Сначала тест"), on: true }, { id: "cause", name: say("Look for the cause of a failure", "Искать причину сбоя"), on: true }, { id: "check", name: say("Check before handing over", "Проверять перед сдачей"), on: true }, { id: "design", name: say("Design of screens", "Оформление экранов"), on: false }],
    instruction: "You implement one card from start to submission in the worktree the brief names. The card gives the goal, the contract and the acceptance; the implementation inside the contract is yours.\n\n## Boundaries\n- Write only in your worktree; run commands there.\n- Never change the card's contract, scope or goal.\n\n## Work\n1. List the cases the acceptance implies. Write a test for each, run it and see it fail.\n2. Write the code. Do not edit the tests to make them pass.",
    models: [{ id: "main|Sonnet", title: "Sonnet", from: main, fromHref: "#/agents/model/main", left: left(76), when: "any", next: true }, { id: "second|Sonnet", title: "Sonnet", from: second, fromHref: "#/agents/model/second", left: left(62), when: "any" }],
    offers: [
      { id: "main|Sonnet", label: "Sonnet", detail: `${main}, ${left(76)}` }, { id: "main|Opus", label: "Opus", detail: `${main}, ${left(76)}` }, { id: "second|Sonnet", label: "Sonnet", detail: `${second}, ${left(62)}` }, { id: "second|Opus", label: "Opus", detail: `${second}, ${left(62)}` },
      { id: "codex|Terra", label: "Terra", detail: `Codex, ${left(29)}` }, { id: "codex|Sol", label: "Sol", detail: `Codex, ${left(29)}` }, { id: "local|Qwen", label: "Qwen4 35B", detail: say("Laptop, without limits", "Ноутбук, без лимитов") },
    ],
    conditions: [
      { id: "any", label: say("Always", "Всегда") }, { id: "spare", label: say("When the others are out of their limit", "Когда у остальных кончился лимит") }, { id: "half", label: say("While more than half of the week is left", "Пока за неделю осталось больше половины") },
      { id: "night", label: say("Only at night", "Только ночью"), detail: say("From 22:00 to 08:00", "С 22:00 до 08:00") }, { id: "returned", label: say("After the work was returned twice", "После двух возвратов на доработку") }, { id: "small", label: say("Only for small tasks", "Только для маленьких задач") },
    ],
  };
};

const limits = (language: Language, hours: number, week: number) => [{ label: language === "ru" ? "5 часов" : "5 hours", left: hours }, { label: language === "ru" ? "Неделя" : "Week", left: week }];
export const sourcesOf = (language: Language, bad = false): Source[] => {
  const say = pick(language);
  const unread = say("The limits cannot be read", "Лимиты не читаются"), monday = say("new on Monday", "сброс в понедельник");
  return [
    { id: "codex", name: "Codex", note: say("new on Wednesday", "сброс в среду"), limits: limits(language, 100, 29) }, { id: "second", name: say("Claude, second", "Claude, вторая"), note: monday, limits: limits(language, 100, 62) },
    { id: "main", name: say("Claude, main", "Claude, основная"), note: bad ? unread : monday, bad, limits: bad ? [] : limits(language, 70, 76) }, { id: "local", name: say("Laptop", "Ноутбук"), note: say("Free, without limits", "Свободна, без лимитов"), limits: [] },
    { id: "key", name: say("API key", "Ключ API"), note: say("Paid by use", "Оплата по расходу"), limits: [] },
  ];
};
export const sourceOf = (language: Language, bad = false): SourceData => {
  const say = pick(language);
  const pauses = [{ id: "no", label: say("Works", "Работает") }, { id: "reset", label: say("Until the limit is new", "До сброса лимита") }, { id: "day", label: say("Until tomorrow", "До завтра") }, { id: "off", label: say("Until I end it", "Пока не включу") }];
  return {
    ...sourcesOf(language, bad)[bad ? 2 : 0], kind: say("Subscription", "Подписка"), note: bad ? say("Since 15:26", "С 15:26") : "", resets: say("5 hours: not begun. Week: new on Wednesday.", "5 часов: не начато. Неделя: сброс в среду."), spare: { hours: 15, week: 5 }, pause: "no", pauses, canSignIn: true,
    roles: rolesOf(language).filter((one) => bad || one.models.includes("Terra")).map((one) => ({ id: one.id, name: one.name, models: bad ? "Sonnet" : "Terra" })), offers: bad ? ["Sonnet", "Opus"] : ["Terra", "Sol"],
  };
};

/** The role as the engine would give it back after a change: which offers are taken, and which model comes next. */
export function settled(data: RoleData, language: Language): RoleData {
  const say = pick(language);
  const taken = new Set(data.models.map((one) => one.id));
  const left = (one: { left: string }) => Number(/\d+/.exec(one.left)?.[0] ?? 100);
  const open = data.models.filter((one) => ["any", "half"].includes(one.when) && (one.when === "any" || left(one) > 50));
  const free = open.length ? open : data.models.filter((one) => one.when === "spare");
  const next = data.first === "left" ? [...free].sort((a, b) => left(b) - left(a))[0] : free[0];
  return { ...data, models: data.models.map((one) => ({ ...one, next: one === next })), offers: roleOf(language).offers.map((one) => (taken.has(one.id) ? { ...one, off: true, detail: `${one.detail!.split(",").slice(0, -1).join(",")}: ${say("already in this role", "уже в этой роли")}` } : one)) };
}
