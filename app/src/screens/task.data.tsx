// What the stories of a task show. The tasks are of this repository and of a made up store; the times are made up.
import type { ReactNode } from "react";
import type { Language } from "../words";
import type { TaskData } from "./Task";

export type TaskState = "ask" | "merge" | "mergeUnseen" | "merging" | "run" | "queued" | "failed" | "stopped" | "done" | "offered" | "tries" | "review" | "mention" | "finding" | "epic";

const Cart = ({ language, sale }: { language: Language; sale?: boolean }) => {
  const ru = language === "ru";
  const line = (name: string, sum: string, strong?: boolean): ReactNode => <span style={{ display: "flex", justifyContent: "space-between", gap: 8, fontWeight: strong ? 600 : 400 }}><span>{name}</span><span>{sum}</span></span>;
  return (
    <span style={{ display: "grid", gap: 6, minHeight: 132, alignContent: "start", padding: 12, borderRadius: 10, background: "#fff", color: "#1b2333", fontSize: 14, lineHeight: "20px" }}>
      <b>{ru ? "Корзина" : "Cart"}</b>{line(ru ? "Кроссовки" : "Shoes", "6 000 ₽")}{sale && line(ru ? "Скидка" : "Discount", "−600 ₽")}{line(ru ? "Итого" : "Total", sale ? "5 400 ₽" : "6 000 ₽", true)}
    </span>
  );
};

/** The task after the owner has said something: it is worked on again, with his words above. */
export function goesOn(data: TaskData, said: string, language: Language): TaskData {
  const ru = language === "ru";
  return { ...data, idle: false, canStop: true, now: { kind: "state", live: true, over: said && (ru ? `Ты ответил: ${said}` : `You said: ${said}`) || (ru ? "В работе" : "In work"), title: ru ? "Агент продолжает работу" : "The agent goes on" },
    steps: data.steps.map((one) => (one.status === "need" ? { ...one, status: "run", note: ru ? "Агент пишет код" : "An agent writes the code" } : one)) };
}

/** What the card says after an act of the owner. */
export function cameOf(data: TaskData, id: string, language: Language): TaskData {
  const said: Record<string, [string, string]> = { publish: ["The review is published", "Ревью опубликовано"], drop: ["Dropped", "Убрано"], read: ["Read, it is not shown any more", "Прочитано, больше не покажется"], file: ["Filed as #1545, it is not in the queue yet", "Заведена как #1545, в очереди её пока нет"], queue: ["The epic is in the queue", "Эпик в очереди"], first: ["It is the first in the queue now", "Теперь первая в очереди"], remove: ["Taken out of the queue", "Убрана из очереди"], retry: ["Tries again", "Пробует снова"], steps: ["It goes on by the new steps", "Продолжится по новым шагам"] };
  const text = said[id];
  if (!text) return data;
  const next = id === "queue" ? { tasks: data.tasks?.map((one) => ({ ...one, note: language === "ru" ? "В очереди" : "In the queue", statusLabel: language === "ru" ? "В очереди" : "In the queue" })) } : {};
  return { ...data, ...next, oldSteps: id === "steps" ? false : data.oldSteps, now: { kind: "state", over: language === "ru" ? "Готово" : "Done", title: text[language === "ru" ? 1 : 0] } };
}

export function taskOf(state: TaskState, language: Language): TaskData {
  const ru = language === "ru";
  const say = (en: string, russian: string) => (ru ? russian : en);
  const issue = (id: number) => ({ name: "GitHub", href: `https://github.com/access-denied1984/vataga/issues/${id}` });
  const wrote = (id: number, note: string) => ({ id: `${id}/author`, name: say("Claude wrote the code", "Claude писал код"), note });
  const checked = (id: number, note: string) => ({ id: `${id}/reviewer`, name: say("Claude checked the code", "Claude проверял код"), note });
  const doneNote = say("Done", "Готово"), later = say("Later", "Потом");
  const finding: TaskData = {
    title: say("A finding becomes a task only with a failed test", "Находка становится задачей, только если есть упавший тест"), where: "#1527, vataga", idle: false, canStop: true, remarks: [], journal: "#/task/1527/journal", tracker: issue(1527),
    now: { kind: "state", over: say("An agent writes the code, 19 min", "Агент пишет код, 19 мин"), live: true, title: say("Run the test before the task is filed", "Запускать тест до создания задачи"), text: say("Step 2 of 4", "Шаг 2 из 4") },
    agents: [{ id: "1527/author", name: say("Claude writes the code", "Claude пишет код"), note: say("Runs these tests", "Запускает эти тесты"), live: true }],
    what: say("Today the agent that corrects a bug writes the test of it too. The test has to be written by the agent that looks into the finding, and the engine has to see it fail before the task is filed.", "Сейчас тест на ошибку пишет тот же агент, который её исправляет. Нужно, чтобы тест писал агент, который разбирает находку, а движок видел, что тест падает, ещё до создания задачи."),
    steps: [
      { title: say("Keep the test in the text of the task", "Хранить тест в тексте задачи"), status: "done", note: doneNote }, { title: say("Run the test before the task is filed", "Запускать тест до создания задачи"), status: "run", note: say("An agent writes the code", "Агент пишет код") },
      { title: say("Make it a part of looking into a finding", "Встроить проверку в разбор находок"), status: "queue", note: later }, { title: say("Ask when nothing can run the test", "Спрашивать, если запустить тест нечем"), status: "queue", note: later },
    ],
  };
  const cart: TaskData = {
    title: say("The cart shows the discount at once", "Корзина сразу показывает скидку"), where: say("#41, My site", "#41, Мой сайт"), idle: true, canStop: true, remarks: [], journal: "#/task/41/journal", tracker: { name: "Forgejo", href: "https://example.com/issues/41" }, steps: [],
    now: { kind: "merge", merge: {
      over: say("Done, 8 min ago", "Готово, 8 мин назад"), branch: "main", text: say("The cart has a line with the discount, and the total counts it.", "В корзине появилась строка со скидкой, итог теперь считается с ней."),
      checks: [say("The checks passed", "Проверки прошли"), say("The reviewer agreed", "Ревьюер одобрил"), say("An agent went through a purchase", "Агент прошёл покупку сам")], before: <Cart language={language} />, after: <Cart language={language} sale />,
      tryUrl: "https://example.com/trial", changesUrl: "https://example.com/changes", changes: say("3 files, 41 lines added, 6 removed", "3 файла, 41 строка добавлена, 6 удалено"),
    } },
    agents: [wrote(41, "14:20 – 14:41"), checked(41, "14:44")], what: say("A buyer sees the discount only at the last step and leaves. Show it at once and count the total with it.", "Покупатель видит скидку только на последнем шаге и бросает корзину. Нужно показать её сразу и посчитать итог с ней."),
  };
  // nobody works on it: the step under way waits
  const still = finding.steps.map((one) => (one.status === "run" ? { ...one, status: "queue" as const, note: say("Waits", "Ждёт") } : one));
  const state_ = (over: string, title: string, text?: string, acts?: { id: string; label: string; kind?: "quiet" }[]): TaskData["now"] => ({ kind: "state", over, title, text, acts });
  const merged: TaskData = { ...cart, canStop: false, changes: { href: "https://example.com/changes", text: say("3 files, 41 lines added, 6 removed", "3 файла, 41 строка добавлена, 6 удалено") }, now: state_(say("Done", "Сделано"), say("Merged into main at 14:52", "Слито в main в 14:52"), say("It took 32 min", "Заняло 32 мин")) };
  const states: Partial<Record<TaskState, () => TaskData>> = {
    run: () => finding, merge: () => cart, done: () => merged,
    ask: () => ({ ...finding, title: say("A task is not merged while its examples are off", "Не сливать задачу, пока её примеры выключены"), where: "#1526, vataga", tracker: issue(1526), agents: [wrote(1526, "15:47 – 15:54")], journal: "#/task/1526/journal",
      now: { kind: "ask", question: { askHref: "#/agent/1526/author",
        over: say("The agent has stopped and waits for your answer", "Агент остановился и ждёт твоего ответа"), title: say("Who adds the missing line to the test stand? The task itself may not change it.", "Кто добавит недостающую строку в тестовый стенд? Самой задаче менять его нельзя."),
        text: say("Without it the tests of the second step fail. The agent tried it: with the line they pass.", "Без неё не проходят тесты второго шага. Агент попробовал: со строкой проходят."), more: { title: say("What line", "Что за строка"), text: say("It tells the stand to keep the list of files.", "Она велит стенду запоминать список файлов."), code: "stand.files = {}" },
        options: [{ id: "added", label: say("I have added it", "Я уже добавил строку"), detail: say("The agent goes on with it", "Агент продолжит с ней"), advised: true }, { id: "allow", label: say("Allow the agent to", "Разрешить агенту"), detail: say("It adds one line, in this task only", "Он добавит одну строку, только в этой задаче") }],
      } },
      what: say("Today the engine does not notice that an agent left the examples of its task off. The task has to go back to the agent while one of them is off.", "Сейчас движок не замечает, что агент оставил примеры своей задачи выключенными. Нужно возвращать её агенту, пока выключен хотя бы один её пример."),
      steps: [{ title: say("See the files of any commit", "Видеть список файлов в любом коммите"), status: "done", note: doneNote }, { title: say("Return the task while its example is off", "Возвращать задачу агенту, если её пример ещё выключен"), status: "need", note: say("Waits for your answer", "Ждёт твоего ответа") }, { title: say("The same for a task cut into parts", "То же для задачи, разбитой на части"), status: "queue", note: later }],
    }),
    mergeUnseen: () => ({ ...cart, title: say("Remove the test that held up the release", "Убрать тест, который задерживал выпуск"), where: "#1535, vataga", tracker: issue(1535), what: undefined, now: { kind: "merge", merge: {
      over: say("Done, 2 min ago", "Готово, 2 мин назад"), branch: "develop", text: say("The test that started the engine five times is gone.", "Теста, который пять раз запускал движок, больше нет."), checks: [say("The checks passed", "Проверки прошли"), say("The reviewer agreed", "Ревьюер одобрил")],
      proof: say("There is nothing to show on a screen: only a test was removed. The other 32 tests of the file pass.", "Показать на экране нечего: удалён только тест. Остальные 32 теста этого файла прошли."), changesUrl: "https://github.com/access-denied1984/vataga/pull/1539", changes: say("1 file, 109 lines removed", "1 файл, 109 строк удалено"),
    } } }),
    merging: () => ({ ...cart, canStop: false, now: state_(say("Merging", "Сливаю"), say("It begins in a few seconds", "Слияние начнётся через несколько секунд"), undefined, [{ id: "cancel", label: say("Cancel", "Отменить") }]) }),
    queued: () => ({ ...finding, oldSteps: true, agents: [], canStop: false, journal: undefined, steps: finding.steps.map((one) => ({ ...one, status: "queue" as const, note: later })), now: state_(say("Third in the queue", "В очереди 3-я"), say("Waits for a free agent", "Ждёт свободного агента"), undefined, [{ id: "first", label: say("Make it the first", "Поставить первой") }, { id: "remove", label: say("Take out of the queue", "Убрать из очереди"), kind: "quiet" }]) }),
    failed: () => ({ ...finding, steps: still, agents: [wrote(1527, "15:12 – 15:31")], now: state_(say("Did not work", "Не получилось"), say("The branch is not pushed", "Не отправляется ветка"), say("GitHub refused it five times. It is tried again by itself in 20 minutes.", "GitHub пять раз отказал в приёме. Сама попробует снова через 20 минут."), [{ id: "retry", label: say("Try now", "Попробовать сейчас") }]) }),
    stopped: () => ({ ...finding, steps: still, agents: [wrote(1527, "15:12 – 15:31")], idle: true, canStop: false, now: state_(say("Stopped by you", "Остановлена тобой"), say("No agent works on it", "Агенты над ней не работают"), undefined, [{ id: "restart", label: say("Start again", "Запустить снова") }]) }),
    offered: () => ({ ...merged, remarks: [{ id: "1", text: say("Show the discount in the letter to the buyer too", "Покажи скидку и в письме покупателю"), state: say("Read by Claude, 15:02", "Прочитал Claude, 15:02"), answer: { by: "Claude", text: say("The letter is made in another place, about an hour of work. Shall I take it on?", "Письмо собирается в другом месте, нужна отдельная правка. Взяться за это?"), offer: true } }] }),
  };
  const site = say("My site", "Мой сайт");
  const bare: TaskData = { ...cart, remarks: undefined, what: undefined, agents: [], journal: undefined, tracker: undefined, canStop: false };
  states.tries = () => ({ ...finding, title: say("Pushing a branch does not go round in circles", "Отправка ветки не ходит по кругу"), where: "#1336, vataga", tracker: issue(1336), what: undefined, agents: [wrote(1336, say("three attempts", "три попытки")), checked(1336, say("three checks", "три проверки"))], steps: [], now: { kind: "ask", question: {
    askHref: "#/agent/1336/author", over: say("The reviewer returned the work a third time", "Ревьюер вернул работу третий раз"), title: say("The attempts are used up. What now?", "Попытки кончились. Как быть?"), text: say("The last remark: when the branch was moved during the push, the engine tries again.", "Последнее замечание: если ветку сдвинули во время отправки, движок всё ещё пробует снова."),
    options: [{ id: "more", label: say("One more attempt", "Дать ещё одну попытку"), detail: say("The agent gets all the remarks", "Агент получит все замечания") }, { id: "accept", label: say("Accept as it is", "Принять как есть"), detail: say("The checks and the merge come next", "Дальше проверки и слияние") }] } } });
  states.review = () => ({ ...bare, title: say("Make the catalogue load faster", "Ускорить загрузку каталога"), where: `PR #12, ${site}`, journal: "#/task/12/journal", tracker: { name: "Forgejo", href: "https://example.com/pulls/12" }, agents: [{ id: "12/reviewer", name: say("Claude wrote the review", "Claude писал ревью"), note: say("4 min ago", "4 мин назад") }],
    now: { kind: "state", over: say("Author of the PR: Anna", "Автор PR: Анна"), title: say("Publish this review?", "Опубликовать это ревью?"), quotes: [say("In general: there are fewer requests, but with an empty catalogue the page fails.", "Общее: запросов стало меньше, но при пустом каталоге страница падает."), say("catalog.js, line 48: check for an empty list before sorting.", "catalog.js, строка 48: проверь пустой список до сортировки.")], acts: [{ id: "publish", label: say("Publish", "Опубликовать"), kind: "need" }, { id: "drop", label: say("Do not publish", "Не публиковать"), kind: "quiet" }] } });
  states.mention = () => ({ ...bare, title: say("Mentioned in \"The cart loses goods\"", "Упомянули в «Корзина теряет товары»"), where: say(`Mention, ${site}`, `Упоминание, ${site}`), tracker: { name: "Forgejo", href: "https://example.com/issues/9" }, now: { kind: "state", over: say("Anna, 14:20", "Анна, 14:20"), title: say("Have a look, please: is it like the last mistake with the cart?", "Посмотри, пожалуйста, это похоже на прошлую ошибку с корзиной?"), acts: [{ id: "read", label: say("I have read it", "Прочитано"), kind: "need" }] } });
  states.finding = () => ({ ...bare, title: say("The test of the settings barely keeps to its time", "Тест настроек едва укладывается в предел времени"), where: say("Finding, vataga", "Находка, vataga"), now: { kind: "state", over: say("Noticed by an agent, #1526", "Заметил агент, #1526"), title: say("28 seconds of 30; under load it fails", "28 секунд при пределе 30, под нагрузкой не проходит"), text: say("It may fail in a task that did not touch it.", "Может упасть у задачи, которая его не трогала."), acts: [{ id: "file", label: say("File a task", "Завести задачу") }, { id: "drop", label: say("Not needed", "Не нужно"), kind: "quiet" }] } });
  states.epic = () => ({ ...bare, title: say("The brand of kochet", "Бренд kochet"), where: "#1518, vataga", tracker: issue(1518), now: { kind: "state", over: say("Epic", "Эпик"), title: say("Not in the queue yet", "Ещё не в очереди"), acts: [{ id: "queue", label: say("Queue the whole epic", "Поставить весь эпик") }] },
    tasks: ([[1519, "Rules and files of the brand", "Правила и файлы бренда"], [1520, "Icon", "Иконка"], [1521, "README", "README"], [1522, "Landing page", "Лендинг"]] as const).map(([id, en, ru]) => ({ id: String(id), number: `#${id}`, title: say(en, ru), status: "queue", statusLabel: say("Not in the queue", "Не в очереди"), note: say("Not in the queue", "Не в очереди") })) });
  return states[state]!();
}
