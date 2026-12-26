import { type ReactNode, useRef, useState } from "react";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, waitFor, within } from "storybook/test";
import type { Language } from "../words";
import { visible } from "./stories";
import { AddMachine, AddTasks, type Answer, ConnectModel, ConnectProject, ConnectTelegram, FirstTask, NewTask } from "./Connect";
import { FirstStart, type StartStep } from "./FirstStart";

const did = { start: fn(), create: fn(), done: fn(), put: fn(), model: fn(), tune: fn() };
type Canvas = ReturnType<typeof within>;
const page = () => within(document.body);
const press = async (name: string | RegExp) => userEvent.click(await page().findByRole("button", { name }));
const field = (name: string) => page().findByLabelText(name, { selector: "input, textarea" });
const closed = () => waitFor(() => expect(page().queryByRole("dialog")).toBeNull());
const soon = (answer: Answer) => new Promise<Answer>((done) => setTimeout(() => done(answer), 60));
const pick = (language: Language) => (en: string, ru: string) => (language === "ru" ? ru : en);
type Outcome = { /** how the first sign-in ends */ signIn?: "stopped" | "none"; phone?: boolean };

/** The first start with a made up engine: what is typed decides what it answers. */
function Start({ language, signIn, phone }: { language: Language } & Outcome) {
  const say = pick(language);
  const [open, setOpen] = useState<StartStep | null>(null);
  const [project, setProject] = useState<string>();
  const signed = useRef(false);
  const [models, setModels] = useState<{ name: string; checks: boolean }[]>([]);
  const [tries, setTries] = useState(0);
  const checked = models.some((one) => one.checks);
  const check = (address: string): Promise<Answer> => {
    if (!/[\\/]/.test(address)) return soon({ ok: false, text: say("This is neither a folder nor a link. Example: github.com/name/project", "Это не папка и не ссылка. Пример: github.com/имя/проект") });
    if (address.includes("private") && !signed.current) return soon({ ok: false, signIn: true, text: say("There is no access to this repository. Sign in to GitHub.", "Нет доступа к этому репозиторию. Войди в GitHub.") });
    setProject(address.split(/[\\/]/).filter(Boolean).pop());
    return soon({ ok: true, facts: [say("Code and tasks: GitHub", "Код и задачи: GitHub"), say("Main branch: main", "Основная ветка: main"), say("Check: npm test", "Проверка: npm test")] });
  };
  return (
    <>
      <FirstStart project={project} models={models.map((one) => one.name)} checked={checked} onStep={setOpen} />
      <ConnectProject isOpen={open === "project"} onClose={() => setOpen(null)} replaces={!!project} phone={phone} check={(address) => check(address)} signIn={() => { signed.current = true; return soon({ ok: true, facts: [] }); }} onFolder={fn()} onTune={did.tune} next={checked ? say("Next: the first task", "Дальше: первая задача") : say("Next: a model", "Дальше: модель")} onNext={() => setOpen(checked ? "task" : "model")} />
      <ConnectModel first isOpen={open === "model"} onClose={() => setOpen(null)} phone={phone} found={models.length ? undefined : "Claude"} services={[{ id: "claude", name: "Claude" }, { id: "codex", name: "Codex" }]} roles={[{ id: "author", name: say("Author", "Автор"), text: "", local: true }, { id: "reviewer", name: say("Reviewer", "Ревьюер"), text: "" }]}
        signIn={() => { setTries(tries + 1); return soon(signIn && !tries ? { ok: false, text: signIn === "stopped" ? say("The sign-in was not finished. Try again.", "Вход не завершён. Попробуй снова.") : say("This account has no subscription that fits. Sign in to another one or choose another way.", "На этом аккаунте нет подходящей подписки. Войди в другой или выбери другой способ.") } : { ok: true, facts: [] }); }}
        connect={(choice) => {
          did.model(choice);
          if (choice.kind === "key" && choice.secret!.length < 16) return soon({ ok: false, text: say("The key was refused. See that it is copied whole.", "Ключ не подошёл. Проверь, что он скопирован целиком.") });
          setModels([...models, { name: choice.kind === "local" ? "Qwen4 35B" : choice.kind === "key" ? say("API key", "Ключ API") : "Claude", checks: choice.kind !== "local" }]);
          return soon({ ok: true, facts: choice.kind === "local" ? [say("The model answers", "Модель отвечает"), say("No limits", "Лимитов нет")] : [say("The limits are read", "Лимиты читаются")] });
        }}
        next={checked ? say("Next: the first task", "Дальше: первая задача") : say("Add a model for the check", "Добавить модель для проверки")} onNext={() => setOpen(checked ? "task" : "model")} />
      <FirstTask isOpen={open === "task"} onClose={() => setOpen(null)} tracker="GitHub" deal={{ project: project ?? "", branch: "main", spare: { hours: 15, week: 5 } }} onStart={(task) => { did.start(task); setOpen(null); }}
        tasks={[{ id: "12", number: "#12", title: say("The sign-in form does not show a mistake", "Форма входа не показывает ошибку") }, { id: "15", number: "#15", assignee: say("Anna", "Анна"), title: say("The search does not find words with an accent", "Поиск не находит слова с буквой «ё»") }]} />
    </>
  );
}
const story = (outcome: Outcome, play: (canvas: Canvas) => Promise<void> = async () => {}, globals?: StoryObj["globals"]): StoryObj => ({
  render: (_, context) => <Start key={context.globals.language} language={context.globals.language} {...outcome} />, globals,
  play: async ({ canvasElement, globals: now }) => { Object.values(did).forEach((one) => one.mockClear()); if (now.language === "ru") await play(within(canvasElement)); },
});
export default { title: "3 Screens/First start and connecting", parameters: { screen: true } } satisfies Meta;

const focused = (name: string) => waitFor(() => expect(page().getByRole("button", { name })).toHaveFocus());
const chooseProject = async () => { await press(/Выбери проект/); await userEvent.type(await field("Папка или ссылка на репозиторий"), "github.com/anna/shelf"); await press("Проверить"); await focused("Дальше: модель"); await press("Дальше: модель"); };
export const FirstScreen = story({}, async (canvas) => { expect(canvas.getByRole("button", { name: /Подключи модель/ })).toBeDisabled(); expect(canvas.queryByRole("button", { name: "Пауза" })).toBeNull(); });
export const FirstScreenOnAPhone = story({ phone: true }, undefined, { viewport: { value: "phone" } });
export const AllTheWay = story({}, async (canvas) => {
  await chooseProject();
  await press(/^Claude/);
  await press("Проверить и подключить");
  await press("Дальше: первая задача");
  await press(/Поиск не находит.*Анна/);
  await press("Не брать");
  await press(/Форма входа/);
  await visible(page().getByText("прежде чем слить код в main"));
  await visible(page().getByText(/это будет видно здесь, в приложении/));
  await press("Начать работу");
  expect(did.start).toHaveBeenCalledWith({ id: "12" });
  await closed();
  expect(canvas.getByRole("button", { name: /Выбери проект.*shelf.*Изменить/ })).toBeEnabled();
});
export const ProjectCannotBeOpened = story({}, async () => {
  await press(/Выбери проект/);
  const address = await field("Папка или ссылка на репозиторий");
  await userEvent.type(address, "shelf");
  await press("Проверить");
  await visible(await page().findByText(/Это не папка и не ссылка/));
  await userEvent.clear(address);
  await userEvent.type(address, "github.com/anna/private");
  await press("Проверить");
  await press("Войти");
  await visible(await page().findByText("Код и задачи: GitHub"));
  await press("Изменить ветку или проверку");
  expect(did.tune).toHaveBeenCalledTimes(1);
});
export const SignInWasNotFinished = story({ signIn: "stopped" }, async () => {
  await chooseProject();
  await press(/Другая подписка/);
  await press("Codex");
  await press("Войти через браузер");
  expect(await page().findByRole("alert")).toHaveTextContent("Вход не завершён");
  await focused("Войти снова");
  await press("Войти снова");
  await press("Проверить и подключить");
  await visible(await page().findByText("Лимиты читаются"));
});
export const KeyWasRefused = story({}, async () => {
  await chooseProject();
  await press(/Ключ API/);
  await userEvent.type(await field("Ключ"), "short{Enter}");
  await visible(await page().findByText(/Ключ не подошёл/));
  await waitFor(async () => expect(await field("Ключ")).toHaveFocus());
  await press("Выбрать другой способ");
  await visible(await page().findByRole("button", { name: /Локальная модель/ }));
});
export const LocalModelIsNotEnough = story({}, async (canvas) => {
  await chooseProject();
  await press(/Локальная модель/);
  await userEvent.type(await field("Адрес модели"), "http://127.0.0.1:8080/v1");
  await press("Проверить и подключить");
  await page().findByText("Модель отвечает");
  await userEvent.keyboard("{Escape}");
  await closed();
  await press(/Подключи модель/);
  await visible(await page().findByRole("button", { name: /Ключ API/ }));   // the ways to connect again, not what came of the last one
  await press("Закрыть");
  await closed();
  expect(canvas.getByRole("button", { name: /Qwen4 35B. Нужна ещё одна/ })).toBeEnabled();
  expect(canvas.getByRole("button", { name: /Поставь первую задачу/ })).toBeDisabled();
});
const only = (render: (language: Language) => ReactNode, play?: (canvas: Canvas) => Promise<void>): StoryObj => ({ ...story({}, play), render: (_, context) => <div key={context.globals.language}>{render(context.globals.language)}</div> });
export const ModelForRoles = only((language) => { const say = pick(language); return <ConnectModel isOpen onClose={fn()} services={[{ id: "claude", name: "Claude" }]} signIn={() => soon({ ok: true, facts: [] })} connect={(choice) => { did.model(choice); return soon({ ok: true, facts: [say("The model answers", "Модель отвечает")] }); }} next={say("Open", "Открыть")} onNext={fn()}
  roles={[{ id: "author", name: say("Author", "Автор"), text: say("Writes the code and its tests", "Пишет код и тесты к нему"), local: true }, { id: "fixer", name: say("Corrections of a PR", "Правки по PR"), text: say("Answers the remarks of people", "Отвечает на замечания людей"), local: true }, { id: "reviewer", name: say("Reviewer", "Ревьюер"), text: say("Checks the work", "Проверяет работу") }]} />; }, async () => {
  await press(/Локальная модель/);
  expect(page().queryByRole("switch", { name: /Ревьюер/ })).toBeNull();
  await userEvent.click(page().getByRole("switch", { name: /Правки по PR/ }));
  await userEvent.type(await field("Адрес модели"), "http://127.0.0.1:8080/v1");
  await press("Проверить и подключить");
  expect(did.model).toHaveBeenCalledWith({ kind: "local", service: undefined, secret: "http://127.0.0.1:8080/v1", roles: ["author"] });
});
const Writing = ({ language }: { language: Language }) => { const [open, setOpen] = useState(true); const say = pick(language); return <><button type="button" className="button" onClick={() => setOpen(true)}>{say("New task", "Новая задача")}</button><NewTask isOpen={open} onClose={() => setOpen(false)} project="site" onCreate={did.create} projects={[{ id: "site", label: say("My site", "Мой сайт"), tracker: "Forgejo" }, { id: "vataga", label: "vataga", tracker: "GitHub" }]} /></>; };
export const WriteATask = only((language) => <Writing language={language} />, async () => {
  await userEvent.type(await field("Что сделать"), "Показать скидку");
  await userEvent.keyboard("{Escape}");
  await closed();
  await press("Новая задача");
  expect(await field("Что сделать")).toHaveValue("Показать скидку");
  await press("Создать и в очередь");
  expect(did.create).toHaveBeenCalledWith({ text: "Показать скидку", project: "site", queue: true });
});
export const TaskWasNotCreated = only((language) => <NewTask isOpen onClose={did.done} project="site" projects={[{ id: "site", label: "shelf", tracker: "GitHub" }]} onCreate={() => Promise.resolve({ ok: false, text: language === "ru" ? "Не создана: GitHub не отвечает. Текст остался здесь." : "Not created: GitHub does not answer. The text is still here." })} />, async () => {
  await userEvent.type(await field("Что сделать"), "Показать скидку");
  await press("Создать и в очередь");
  expect(await page().findByRole("alert")).toHaveTextContent("Не создана");
  expect(await field("Что сделать")).toHaveValue("Показать скидку");
  expect(did.done).not.toHaveBeenCalled();
});
export const RequestBrokeOff = only((language) => <NewTask isOpen onClose={did.done} project="site" projects={[{ id: "site", label: language === "ru" ? "Мой сайт" : "My site", tracker: "GitHub" }]} onCreate={() => Promise.reject(new Error("the line broke"))} />, async () => {
  await userEvent.type(await field("Что сделать"), "Показать скидку");
  await press("Создать и в очередь");
  expect(await page().findByRole("alert")).toHaveTextContent("Движок не ответил");
  expect(page().getByRole("button", { name: "Создать и в очередь" })).toBeEnabled();
  expect(await field("Что сделать")).toHaveValue("Показать скидку");
});
const Adding = ({ language }: { language: Language }) => {
  const say = pick(language);
  const [queued, set] = useState<string[]>(["1528"]);
  const task = (id: string, title: string, assignee?: string, status = say("new", "новая")) => ({ status, id, number: `#${id}`, title, assignee, queued: queued.includes(id) });
  return <AddTasks isOpen onClose={fn()} onNew={fn()} onPut={(id, on) => { did.put(id, on); set(on ? [...queued, id] : queued.filter((one) => one !== id)); }} groups={[{ title: say("Agents do their work well", "Агенты работают надёжно"), tasks: [task("1528", say("The author of a correction cannot change the test", "Автор исправления не может менять тест ошибки"), "me"), task("1542", say("A long answer of the tracker does not hold the other tasks", "Долгий опрос трекера не задерживает остальные задачи"), say("Anna", "Анна"))] }, { title: say("New", "Новые"), tasks: [task("1544", say("A task that breaks the rules is not started", "Задача, которая нарушает правила, не запускается"), undefined, say("ready", "готова"))] }]} />;
};
export const AddToTheQueue = only((language) => <Adding language={language} />, async () => {
  await press("В очередь: Долгий опрос трекера не задерживает остальные задачи");
  await visible(await page().findByText(/назначена другому человеку/));
  expect(did.put).not.toHaveBeenCalled();
  await press("Не брать");
  await press(/^Статус/);
  await userEvent.click(await page().findByRole("radio", { name: "готова" }));
  await userEvent.click(page().getAllByRole("button", { name: "Готово" }).at(-1)!);
  await waitFor(() => expect(page().queryByText(/Долгий опрос/)).toBeNull());
  await userEvent.type(await field("Найти задачу"), "1544");
  expect(page().queryByText(/Долгий опрос/)).toBeNull();
  await press("В очередь: Задача, которая нарушает правила, не запускается");
  expect(did.put).toHaveBeenCalledWith("1544", true);
  expect(await page().findByRole("button", { name: /^В очереди: Задача, которая/ })).toHaveAttribute("aria-pressed", "true");
});
export const Telegram = only((language) => { const say = pick(language); return <ConnectTelegram isOpen onClose={fn()} useKey={(key) => soon(key.includes(":") ? { ok: true, facts: [] } : { ok: false, text: say("Telegram does not know this key. Copy it from @BotFather once more.", "Telegram не знает такого ключа. Скопируй его у @BotFather ещё раз.") })} meet={() => soon({ ok: true, facts: [] })} onDone={did.done} />; }, async () => {
  await userEvent.type(await field("Ключ бота"), "abc");
  await press("Дальше");
  await visible(await page().findByText(/Telegram не знает такого ключа/));
  await userEvent.type(await field("Ключ бота"), ":def");
  await press("Дальше");
  await press("Готово, написал");
  await waitFor(() => expect(did.done).toHaveBeenCalledTimes(1));
});
export const AnotherMachine = only(() => <AddMachine isOpen onClose={fn()} code="K7M2 9QXD" minutes={10} />, async () => { await visible(await page().findByText("Код действует 10 минут.")); });
export const English: StoryObj = { ...story({}), globals: { language: "en" }, play: async ({ canvasElement }) => expect(canvasElement.textContent).not.toMatch(/[а-яё]/i) };
