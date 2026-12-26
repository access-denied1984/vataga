// What the stories of the main screen show. The tasks are of this repository, the times and the second project are made up.
import type { Language } from "../words";
import type { HomeData, Line } from "./Home";

type Both = Record<Language, string>;
const line = (id: number, en: string, ru: string, note?: Both) => (language: Language): Line => ({ id: String(id), number: `#${id}`, title: { en, ru }[language], note: note?.[language] });
const both = (en: string, ru: string): Both => ({ en, ru });
const merge = both("Merge the finished work?", "Слить готовую работу?");
const writes = (n: number) => both(`An agent writes the code, ${n} min`, `Агент пишет код, ${n} мин`);
const merged = (at: string) => both(`Merged at ${at}`, `Слито в ${at}`);
const waits = both("Waits for a free agent", "Ждёт свободного агента");

const NEED = [
  line(1526, "A task is not merged while its examples are off", "Не сливать задачу, пока её примеры выключены", both("Who adds the line to the test stand?", "Кто добавит строку в тестовый стенд?")),
  line(1535, "Remove the test that held up the release", "Убрать тест, который задерживал выпуск", merge),
];
const MANY = [
  line(1540, "The cart shows the discount at once", "Корзина сразу показывает скидку", merge),
  line(1541, "The export of an empty list", "Экспорт пустого списка", both("Should an empty list be exported?", "Нужен ли экспорт пустого списка?")),
  line(1543, "The search finds words with an accent", "Поиск находит слова с буквой «ё»", merge),
];
const RUN = [
  line(1529, "A damaged journal of one task does not stop the others", "Повреждённый журнал одной задачи не останавливает другие", writes(21)),
  line(1527, "A finding becomes a task only with a failed test", "Находка становится задачей, только если есть упавший тест", writes(19)),
];
const QUEUE = [
  line(1528, "The author of a fix cannot change the test of the bug", "Автор исправления не может менять тест ошибки", both("Begins after #1527", "Начнётся после #1527")),
  line(1542, "The result check names the file it read", "Проверка результата называет прочитанный файл", waits),
  line(1537, "Small changes are merged without a question", "Мелкие правки сливаются без вопроса", waits),
  line(1288, "The report counts the time of the checks", "Отчёт считает время проверок", waits),
];
const DONE = [
  line(1536, "A test of the plan counts with all of its examples", "Тест из плана засчитывается вместе со всеми примерами", merged("14:38")),
  line(1496, "The core records finished runs first", "Ядро сначала записывает законченное и вовремя останавливается", merged("13:46")),
  line(1298, "The core serves alone, without the old daemon", "Ядро работает само, без старого демона", merged("08:51")),
  line(1297, "A runner takes its tasks itself", "Машина сама берёт себе задачи", merged("07:20")),
];
const FAILED = [line(1191, "It is seen why the work of an agent failed", "Видно, почему сорвалась работа агента", both("The branch is not pushed. It is tried again by itself", "Не отправляется ветка. Попробует снова сама"))];

const MENTIONS = [line(1424, "Each result of a step leads somewhere", "У каждого результата шага есть продолжение", both("Anna: what do you think of this name?", "Анна: что думаешь об этом названии?"))];

export type State = "need" | "run" | "many" | "stopped" | "paused" | "offline" | "done";

export function homeOf(state: State, language: Language): HomeData {
  const of = (lines: ((language: Language) => Line)[]) => lines.map((one) => one(language));
  const base: HomeData = { need: [], mentions: [], lost: 0, services: [], failed: [], run: of(RUN), held: [], queue: of(QUEUE.slice(0, 1)), done: of(DONE), agents: 4, projects: [{ id: "vataga", name: "vataga" }, { id: "site", name: language === "ru" ? "Мой сайт" : "My site" }] };
  const again = { en: "Begins when the subscription works", ru: "Начнётся, когда заработает подписка" }[language];
  const states: Record<State, Partial<HomeData>> = {
    need: { need: of(NEED) }, run: {}, many: { need: of([...NEED, ...MANY]), failed: of(FAILED), queue: of(QUEUE), mentions: of(MENTIONS), lost: 2, services: [language === "ru" ? { title: "GitHub не отвечает", text: "С 15:40. Ждут 2 задачи, остальные идут." } : { title: "GitHub does not answer", text: "Since 15:40. 2 tasks wait, the others go on." }] },
    stopped: {
      run: [], held: of(RUN).map((one) => ({ ...one, note: again })),
      problem: language === "ru"
        ? { title: "Не читаются лимиты основной подписки", text: "Пока это так, движок не начинает новые задачи.", minutes: 28, actions: [{ id: "sign-in", label: "Войти заново" }, { id: "without", label: "Работать без неё" }] }
        : { title: "The limits of the main subscription cannot be read", text: "Until they can, the engine begins no new task.", minutes: 28, actions: [{ id: "sign-in", label: "Sign in again" }, { id: "without", label: "Work without it" }] },
    },
    paused: { paused: "soft" }, offline: { need: of(NEED), offlineSince: "15:54" }, done: { run: [], queue: [] },
  };
  return { ...base, ...states[state] };
}
