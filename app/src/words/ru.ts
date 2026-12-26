import type { Words } from "./en";

const forms = new Intl.PluralRules("ru");
const count = (n: number, one: string, few: string, many: string) => `${n} ${{ one, few, many, other: few, zero: many, two: few }[forms.select(n)]}`;

export const ru: Words = {
  nav: { label: "Разделы", tasks: "Задачи", agents: "Агенты", projects: "Проекты", report: "Отчёт", home: "kochet, к задачам", notices: "Уведомления", settings: "Настройки", waiting: (n) => `ждут: ${n}` },
  head: {
    need: "Нужен ты", needText: (n) => (n === 1 ? "" : `${count(n, "решение ждёт", "решения ждут", "решений ждут")} тебя`),
    run: "Работа идёт", runText: "От тебя ничего не нужно.", soon: "Скоро начнём", soonText: "Агенты вот-вот возьмут задачу из очереди.",
    done: "Всё сделано", doneText: "Очередь пуста.", stopped: "Работа стоит", stoppedText: (minutes) => `Уже ${count(minutes, "минуту", "минуты", "минут")} не начинается ничего нового.`,
    paused: "Пауза", pausedSoft: "Агенты доделают текущий шаг и остановятся.", pausedHard: "Агенты остановлены.",
    offline: "Нет связи", offlineText: (at) => `Движок не отвечает. Здесь то, что было в ${at}.`, allProjects: "Все проекты", chooseProject: "Показать проект",
  },
  groups: { need: "Ждут решения", failed: "Не получилось", run: "В работе", interrupted: "Прервано", interruptedNote: "Продолжится после паузы", mentions: "Тебя упомянули", held: "Ждут починки", queue: "Очередь", done: "Сделано сегодня", more: (n) => `Ещё ${n}`, queueEmpty: "Пусто. Добавь задачу, и агенты за неё возьмутся." },
  status: { need: "Ждёт решения", run: "В работе", queue: "В очереди", done: "Сделано", failed: "Не получилось" },
  queue: { list: "Очередь", move: "Передвинуть", first: "Сделать первой", higher: "Выше", lower: "Ниже", remove: "Убрать из очереди", removed: "Убрана", putBack: "Вернуть",
    lost: (n) => `${count(n, "задача не возьмётся", "задачи не возьмутся", "задач не возьмутся")}`, lostText: "Стоят в очереди, но уже закрыты", add: "Добавить задачу", agents: "Агентов сразу", fewer: "Меньше агентов", more: "Больше агентов" },
  pause: { button: "Пауза", resume: "Продолжить", title: "Пауза", text: (n) => `Сейчас ${forms.select(n) === "one" ? "работает" : "работают"} ${count(n, "агент", "агента", "агентов")}.`, soft: "Дать закончить", softText: "Доделают текущий шаг, новое не начнётся", hard: "Прервать сейчас", hardText: "Написанное сохранится, шаг повторится позже", cancel: "Не ставить на паузу" },
  problem: { label: "Причина", waiting: (n) => `Из-за этого ${count(n, "задача ждёт", "задачи ждут", "задач ждут")}.` },
  all: { title: "Все задачи", text: "Поиск, эпики, сделанные раньше, находки агентов" },
};
