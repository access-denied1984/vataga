// The rows of the projects and the settings, in both languages side by side: [English, Russian].
import type { Row, Section } from "../parts/Form";
import type { PickOption } from "../parts/Pick";
import type { Language } from "./index";

type Two = [string, string];
export type Seen = { language: Language; /** from a phone some rows are only read */ phone: boolean };

export function fieldsOf({ language, phone }: Seen) {
  const t = ([en, ru]: Two) => (language === "ru" ? ru : en);
  const option = (id: string, label: Two, detail?: Two): PickOption => ({ id, label: t(label), detail: detail && t(detail) });
  const computer = phone ? t(["What has no arrow is changed on the computer.", "Строки без стрелки меняются на компьютере."]) : undefined;
  const row = (id: string, label: Two, rest: { kind: Row["kind"]; locked?: string } & Record<string, unknown>, detail?: Two) => ({ id, label: t(label), detail: detail && t(detail), ...rest }) as Row;
  const pick = (id: string, label: Two, options: PickOption[], more: { detail?: Two; locked?: string } = {}) => row(id, label, { kind: "pick", options, locked: more.locked }, more.detail);
  const on = (id: string, label: Two, detail?: Two, locked?: string) => row(id, label, { kind: "switch", locked }, detail);
  const link = (id: string, label: Two, href: string, detail?: string) => ({ id, label: t(label), kind: "link", href, detail }) as Row;
  const clock = "([01]\\d|2[0-3]):[0-5]\\d";
  const hours = { kind: "hours" as const, from: t(["From", "С"]), to: t(["To", "До"]) };
  const branch = { pattern: /^(?![-/])(?!.*(\.\.|\/\/|@\{))(?!.*(\.lock|\/|\.)$)[^\s~^:?*[\\]+$/, wrong: t(["Git allows no such name of a branch", "Git не допускает такое имя ветки"]) };
  const section = (title: Two, rows: Row[], hint?: Two): Section => ({ title: t(title), rows, hint: hint && t(hint) });

  const languages = [option("ru", ["Russian", "Русский"]), option("en", ["English", "English"])];
  const ask = [option("me", ["Ask me", "Спросить меня"]), option("self", ["By themselves", "Сами"], ["The agents do it without a question", "Агенты сделают это без вопроса"])];
  const screens = [option("tasks", ["Tasks", "Задачи"]), option("agents", ["Agents", "Агенты"]), option("projects", ["Projects", "Проекты"]), option("report", ["Report", "Отчёт"])];

  return {
    project: (id: string, now: { code: string; tracker: string; busy: string; languages: string; hours: boolean }): Section[] => [
      section(["Work", "Работа"], [
        pick("mode", ["When to work", "Когда работать"], [option("always", ["Always", "Всегда"]), option("hours", ["By hours", "По часам"]), option("pause", ["Pause", "Пауза"], ["The agents end their step and stop", "Агенты доделают текущий шаг и остановятся"])]),
        ...(now.hours ? [row("hours", ["Hours", "Часы"], hours)] : []),
        row("parallel", ["Agents in this project", "Агентов в этом проекте"], { kind: "number", max: 20 }),
      ]),
      section(["When to ask me", "Когда спрашивать меня"], [
        pick("merge", ["Merge finished code", "Слить готовый код"], ask, { locked: computer }), pick("push", ["Push to the main branch without a PR", "Отправить в основную ветку без PR"], ask, { locked: computer }), pick("corrections", ["Push corrections to a PR", "Отправить правки в PR"], ask, { locked: computer }),
        pick("review", ["Publish a review of somebody's PR", "Опубликовать ревью чужого PR"], ask, { locked: computer }), pick("reply", ["Answer people in a PR", "Ответить людям в PR"], ask, { locked: computer }), pick("file", ["File a new task", "Завести новую задачу"], ask),
        pick("questions", ["Questions of agents", "Вопросы агентов"], [option("helper", ["The helper first", "Сначала помощник"], ["You are asked when it cannot answer", "Тебя спросят, если он не сможет ответить"]), option("me", ["Me at once", "Сразу мне"])], { locked: computer }),
        row("always", ["Always ask me about", "Всегда спрашивать меня про"], { kind: "several", locked: computer, options: [option("money", ["Money", "Деньги"]), option("keys", ["Keys and access", "Ключи и доступы"]), option("product", ["What the product is for", "Смысл продукта"]), option("servers", ["Servers and deployment", "Инфраструктуру"])] }),
      ]),
      section(["More", "Подробнее"], [
        link("work", ["What the agents take", "Чем заняты агенты"], `#/projects/${id}/work`, now.busy), link("code", ["Branch and checks", "Ветка и проверки"], `#/projects/${id}/code`, now.code), link("tracker", ["Tracker", "Трекер"], `#/projects/${id}/tracker`, now.tracker),
        link("languages", ["Languages", "Языки"], `#/projects/${id}/languages`, now.languages), link("flow", ["How a task goes", "Как проходит задача"], `#/projects/${id}/flow`, t(["The steps from the queue to the merge", "Шаги от очереди до слияния"])),
      ]),
      section(["Actions", "Действия"], [row("disconnect", ["Disconnect the project", "Отключить проект"], { kind: "act", danger: true, sure: t(["Disconnect the project?", "Отключить проект?"]), yes: t(["Disconnect", "Отключить"]) }, ["The code and the tasks stay where they are", "Код и задачи останутся на месте"])]),
    ],
    work: (): Section[] => [
      section(["They take by themselves", "Берут сами"], [on("queue", ["Tasks of the queue", "Задачи из очереди"], undefined, computer), on("others", ["PRs of others", "Чужие PR"], ["They write a review", "Пишут ревью"], computer), on("remarks", ["Remarks on our PRs", "Замечания к нашим PR"], ["They correct and answer", "Исправляют и отвечают"], computer), on("left", ["What was put off", "Отложенное"], ["They file tasks of what was left out", "Заводят задачи из того, что не вошло в работу"], computer)], ["What is off the agents do not take.", "Выключенное агенты не берут."]),
      section(["Mentions", "Упоминания"], [on("mentions", ["Show me", "Показывать мне"], ["When you are mentioned in the tracker, it comes to the main screen", "Когда тебя упомянули в трекере, это придёт на главный экран"])]),
      section(["Findings", "Находки"], [pick("findings", ["When an agent notices a problem", "Когда агент заметил проблему"], [option("record", ["Only record it", "Только записать"]), option("look", ["Check it and file a task", "Проверить и завести задачу"])], { locked: computer })]),
    ],
    code: (own: boolean): Section[] => [
      section(["Merge", "Слияние"], [
        row("base", ["Main branch", "Основная ветка"], { kind: "text", allowed: branch }), pick("how", ["How to merge", "Как сливать"], [option("merge", ["With a merge commit", "С коммитом слияния"]), option("squash", ["As one commit", "Одним коммитом"]), option("rebase", ["Move the commits", "Перенести коммиты"])]),
        pick("epic", ["How to merge an epic", "Как сливать эпик"], [option("one", ["Task by task", "По одной задаче"]), option("all", ["All together", "Все вместе"], ["The epic has a branch of its own", "У эпика своя ветка"])]), on("fresh", ["Only on the newest main branch", "Только со свежей основной веткой"], ["When it has moved, the checks run again", "Если она ушла вперёд, проверки пройдут снова"], computer),
      ]),
      section(["Checks", "Проверки"], [
        pick("where", ["Where the checks run", "Где идут проверки"], [option("host", ["Where the code is", "В трекере кода"], ["GitHub Actions and the like", "GitHub Actions и подобные"]), option("here", ["On this machine", "На этой машине"]), option("both", ["In both places", "И там, и там"])], { locked: computer }),
        ...(own ? [row("command", ["Command of the check", "Команда проверки"], { kind: "text", locked: computer })] : []), on("live", ["Live check", "Живая проверка"], ["Only tasks with the label qa: an agent opens the app and goes through it as a person does", "Только у задач с меткой qa: агент открывает приложение и проходит его, как человек"], computer),
      ]),
    ],
    tracker: (name: string): Section[] => [{ title: name, rows: [
      row("connected", ["Connected", "Подключён"], { kind: "fact", value: t(["Answers", "Отвечает"]) }), row("statuses", ["Statuses", "Статусы"], { kind: "text", hint: t(["In the order: queue, in work, done", "По порядку: очередь, в работе, готово"]), allowed: { pattern: /^[^,]*[^,\s][^,]*(,[^,]*[^,\s][^,]*){2}$/, wrong: t(["Three names with commas between them are needed", "Нужны три названия через запятую"]) } }),
      on("assign", ["Assign what is taken to me", "Назначать взятое на меня"], ["Only tasks of nobody: others see that it is taken", "Только ничьи задачи: другие увидят, что она занята"]), on("hook", ["Hear of changes at once", "Узнавать об изменениях сразу"], ["Else it is asked every few minutes", "Иначе проверка раз в несколько минут"]), on("mirror", ["Repeat the remarks there", "Повторять там уточнения"], ["In an open project everybody sees them", "В открытом проекте их увидят все"], computer),
    ] }],
    languages: (): Section[] => [section(["What language to write in", "На каком языке писать"], [pick("tasks", ["Tasks", "Задачи"], languages), pick("prs", ["Pull requests", "Pull request"], languages), pick("owner", ["Questions to you", "Вопросы к тебе"], languages)])],
    settings: (now: { telegram: string; machines: string; access: string }): Section[] => [
      section(["App", "Приложение"], [link("look", ["Look", "Вид"], "#/settings/look", t(["Theme, text, language, first screen", "Оформление, текст, язык, первый экран"])), link("notices", ["Notifications", "Уведомления"], "#/settings/notices", now.telegram)]),
      section(["System", "Система"], [link("machines", ["Machines", "Машины"], "#/settings/machines", now.machines), link("access", ["Access", "Доступ"], "#/settings/access", now.access), link("engine", ["Engine", "Движок"], "#/settings/engine", t(["Updates and state", "Обновления и состояние"])), link("find", ["Find a setting", "Найти настройку"], "#/settings/find", t(["All, the rare ones too", "Все, в том числе редкие"]))]),
    ],
    look: (): Section[] => [
      section(["Theme", "Оформление"], [pick("theme", ["Theme", "Тема"], [option("kochet", ["With the scene", "С пейзажем"]), option("plain", ["Plain", "Простая"])]), pick("light", ["Day and night", "День и ночь"], [option("clock", ["By the time of day", "По времени суток"]), option("system", ["As the system", "Как в системе"]), option("day", ["Always day", "Всегда день"]), option("night", ["Always night", "Всегда ночь"])])]),
      section(["Text", "Текст"], [pick("size", ["Size of the text", "Размер текста"], [option("small", ["Smaller", "Мельче"]), option("usual", ["Usual", "Обычный"]), option("big", ["Larger", "Крупнее"])]), pick("dense", ["Lists", "Плотность списков"], [option("airy", ["Airy", "Просторно"]), option("dense", ["Dense", "Плотно"])]), pick("font", ["Font", "Шрифт"], [option("onest", ["Onest", "Onest"]), option("system", ["Of the system", "Системный"])]), pick("language", ["Language", "Язык"], languages)]),
      section(["First screen", "Первый экран"], [pick("firstPhone", ["On a phone", "На телефоне"], screens), pick("firstComputer", ["On a computer", "На компьютере"], screens)]),
    ],
    notices: (connected: boolean): Section[] => [
      section(["Telegram", "Telegram"], connected
        ? [on("telegram", ["Send to Telegram", "Присылать в Telegram"], ["You can answer right there", "Ответить можно прямо там"], computer), row("what", ["What to send", "Что присылать"], { kind: "several", locked: computer, options: [option("questions", ["Questions of agents", "Вопросы агентов"]), option("merges", ["Can be merged", "Можно сливать"]), option("tries", ["Attempts are used up", "Попытки кончились"]), option("stands", ["Work stands still", "Работа стоит"]), option("done", ["Merged", "Слито"])] }), row("test", ["Send a trial message", "Отправить пробное"], { kind: "act" })]
        : [row("connect", ["Connect Telegram", "Подключить Telegram"], { kind: "act" }, ["Not connected, the notifications are only here", "Не подключён, уведомления только здесь"])]),
      section(["When", "Когда"], [row("quiet", ["Quiet hours", "Тихие часы"], { ...hours, locked: computer }), row("digest", ["When to send the digest", "Когда присылать сводку"], { kind: "text", locked: computer, hint: t(["One time or several, for example 09:00, 18:00", "Одно время или несколько, например 09:00, 18:00"]), allowed: { pattern: new RegExp(`^${clock}(, *${clock})*$`), wrong: t(["Write the time as 09:00", "Напиши время так: 09:00"]) } })], ["In the quiet hours the messages wait and come when the hours end.", "В тихие часы сообщения копятся и приходят, когда часы закончатся."]),
    ],
    machines: (all: { id: string; name: string; text: string }[]): Section[] => [section(["Connected", "Подключены"], [...all.map((one) => ({ id: one.id, label: one.name, detail: one.text, kind: "link", href: `#/settings/machines/${one.id}` }) as Row), row("add", ["Add a machine", "Добавить машину"], { kind: "act" })], ["The main one gives the tasks out. When a machine is gone, another takes its tasks.", "Главная раздаёт задачи остальным. Если машина пропадёт, её задачи возьмёт другая."])],
    access: (open: boolean): Section[] => [section(["From where it opens", "Откуда открывается"], [on("internet", ["Open from the internet", "Открыть из интернета"], ["For a phone and Telegram. You sign in with your Telegram", "Для телефона и Telegram. Вход через твой Telegram"], computer), ...(open ? [pick("who", ["Who can sign in", "Кто может войти"], [option("me", ["Only you", "Только ты"]), option("team", ["You and the team", "Ты и команда"], ["Everybody of the team can answer the agents and merge", "Все в команде смогут отвечать агентам и сливать код"])], { locked: computer })] : [])], ["The app shows keys and passwords to nobody, you included.", "Ключи и пароли приложение не показывает никому, даже тебе."])],
    writes: (all: { id: string; text: string; at: string }[]): Section[] => [section(["No answer came", "Ответ не пришёл"], [...all.map((one) => ({ id: one.id, label: one.text, kind: "fact", value: one.at }) as Row), ...(all.length ? [row("recheck", ["Look again", "Проверить ещё раз"], { kind: "act" }, ["The engine asks GitHub what came of them", "Движок спросит у GitHub, чем они закончились"])] : [])], all.length ? ["Until it is known, the engine does not repeat them: a comment could come twice.", "Пока это неизвестно, движок их не повторяет, иначе комментарий может появиться дважды."] : ["There are none.", "Таких нет."])],
    machine: (one: { id: string; version: string; main: boolean; old: boolean; projects: { id: string; name: string }[] }): Section[] => [
      section(["State", "Состояние"], [row("link", ["Connection", "Связь"], { kind: "fact", value: t(["Answers", "Отвечает"]) }), row("version", ["Version", "Версия"], { kind: "fact", value: one.version }), ...(one.old ? [row("updateMachine", ["Update", "Обновить"], { kind: "act" }, ["It first ends the work under way", "Сначала закончит то, что начала"])] : [])]),
      section(["Takes the tasks of", "Берёт задачи из проектов"], one.projects.map((project) => ({ id: `takes.${project.id}`, label: project.name, kind: "switch", locked: computer }) as Row)),
      section(["More", "Подробнее"], [link("rare", ["Settings of this machine", "Настройки этой машины"], `#/settings/machines/${one.id}/rare`, t(["Those of the engine that works on it", "Те, что у движка на ней"]))]),
      ...(one.main ? [] : [section(["Actions", "Действия"], [row("remove", ["Remove the machine", "Удалить машину"], { kind: "act", danger: true, locked: computer, sure: t(["Remove the machine?", "Удалить машину?"]), yes: t(["Remove", "Удалить"]) }, ["Its tasks go to the others", "Её задачи возьмут остальные"])])]),
    ],
    rare: (): Section[] => [section(["Rare", "Редкие"], [
      row("poll", ["How often to ask GitHub", "Как часто опрашивать GitHub"], { kind: "number", min: 10, max: 600, unit: t(["s", "с"]) }), row("wait", ["How long to wait until an agent stops", "Сколько ждать остановки агента"], { kind: "number", min: 1, max: 600, unit: t(["s", "с"]), locked: computer }),
      row("disk", ["Free space at which the work stops, MB", "Свободное место, при котором работа встаёт, МБ"], { kind: "text", locked: computer, allowed: { pattern: /^\d+$/, wrong: t(["Only digits", "Только цифры"]) } }), row("naming", ["Name of a new branch", "Имя новой ветки"], { kind: "text", hint: t(["{id} is the number of the task, {slug} its name", "{id} это номер задачи, {slug} её название"]), allowed: branch }),
      row("history", ["How long to keep the history of events", "Сколько хранить историю событий"], { kind: "number", min: 1, max: 365, unit: t(["d", "дн"]) }),
    ], ["Most people never need these.", "Обычно их менять не нужно."])],
    engine: (version: string, writes: string): Section[] => [
      section(["Updates", "Обновления"], [row("version", ["Version", "Версия"], { kind: "fact", value: version }, ["The newest", "Последняя"]), on("update", ["Update by itself", "Обновляться самому"], ["An update does not interrupt the agents at work", "Работающих агентов обновление не прерывает"], computer), row("look", ["Look for an update now", "Проверить обновление сейчас"], { kind: "act" })]),
      section(["State", "Состояние"], [link("writes", ["Writes to GitHub without an answer", "Незаконченные записи в GitHub"], "#/settings/engine/writes", writes), row("check", ["Check everything", "Проверить всё"], { kind: "act" }, ["Access, tools, room on the disk", "Доступы, инструменты, место на диске"])]),
      section(["Actions", "Действия"], [row("restart", ["Restart", "Перезапустить"], { kind: "act", danger: true, sure: t(["Restart the engine?", "Перезапустить движок?"]) }, ["The agents go on with their work", "Агенты продолжат работу"])]),
    ],
  };
}
