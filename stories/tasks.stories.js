// The Tasks screen in each of its states: the page's own code, answered by the fixtures of `states.json`.
import { expect, userEvent, waitFor, within } from "storybook/test";
import { render as screen } from "./harness.js";
import { fixtureOf, handlerOf, handlersFor } from "./mocks/handlers.js";

export default { title: "Tasks" };

const rows = (canvas) => [...canvas.querySelectorAll("ion-item[data-ref]")].map((row) => row.dataset.ref);
const shown = async (canvasElement) => { await canvasElement.querySelector("main").ready; return canvasElement; };

// `page`: the render of another page than the list; `first`: handlers that answer before the fixtures' own.
const story = (fixtures, play, { page = () => screen("tasks", "tasks"), first = [] } = {}) => ({
  render: page,
  parameters: { msw: { handlers: [...first, ...handlersFor(...[fixtures].flat())] } },
  play: async ({ canvasElement }) => play(within(await shown(canvasElement)), canvasElement),
});

export const Empty = story("tasks/empty.json", async (canvas, root) => {
  await expect(canvas.getByText("No tasks.")).toBeInTheDocument();
  expect(rows(root)).toEqual([]);
});

export const Running = story("tasks/running.json", async (canvas, root) => {
  expect(rows(root)).toEqual(["demo/app#11"]);
  await expect(canvas.getByText("Add the export button")).toBeInTheDocument();
  await expect(canvas.getByText("Tests are green.")).toBeInTheDocument();
});

export const AgentQuestion = story("tasks/agent_question.json", async (canvas, root) => {
  expect(rows(root)).toEqual(["demo/app#12"]);
  await expect(canvas.getByText("asks the owner")).toBeInTheDocument();
});

export const NowWithoutEnded = story("tasks/now_without_ended.json", async (canvas, root) => {
  expect(rows(root)).toEqual(["demo/app#13"]);
  expect(canvas.queryByText("Fix the footer")).toBeNull();
});

export const DoneThisWeek = story("tasks/done_this_week.json", async (canvas, root) => {
  await userEvent.click(root.querySelector('ion-segment-button[value="done"]'));
  await waitFor(() => expect(rows(root)).toEqual(["demo/app#15", "demo/app#16"]));
});

export const GroupedByEpic = story("tasks/grouped_by_epic.json", async (canvas, root) => {
  expect(rows(root)).toEqual(["demo/app#17", "demo/app#19", "demo/app#20"]);
  await expect(canvas.getByText("Onboarding · 1/3")).toBeInTheDocument();
  await expect(canvas.getByText("demo/app#e-2 · not read yet")).toBeInTheDocument();
  await expect(canvas.getByText("No epic")).toBeInTheDocument();
});

export const TwoRepositories = story(["tasks/grouped_by_epic.json", "tasks/queue_two_repositories.json", "settings/section_queue.json"], async (canvas, root) => {
  await userEvent.click(root.querySelector('ion-segment-button[value="queue"]'));
  await waitFor(() => expect(root.querySelectorAll("ion-list[data-repository]")).toHaveLength(2));
  const [app, site] = root.querySelectorAll("ion-list[data-repository]");
  await expect(within(app).getByText("demo/app · 1 of 3 slots")).toBeInTheDocument();
  await expect(within(app).getByText("Always")).toBeInTheDocument();
  await expect(within(site).getByText("Schedule")).toBeInTheDocument();
  expect(site.querySelector("[data-repository-schedule]").value).toBe("22:00-07:00");
});

// The page of a task the owner stopped: "Start again" offers a fresh branch (first) or the old branch with its open pull
// request, and posts the choice.
const restarts = [];
export const StoppedTaskRestart = story(["task/stopped.json", "task/restart_ok.json"], async (canvas, root) => {
  restarts.length = 0;
  await userEvent.click(await within(document.getElementById("footer")).findByText("Start again"));
  const offered = await waitFor(() => {
    const found = document.querySelector("ion-action-sheet");
    expect(found).not.toBeNull();
    return found;
  });
  expect(offered.buttons.map((one) => one.text)).toEqual(["On a fresh branch", "On the old branch, the pull request stays", "Cancel"]);
  await offered.buttons[1].handler();
  await waitFor(() => expect(restarts).toEqual([{ ref: "demo/app#21", keep_branch: true }]));
  await offered.buttons[0].handler();
  await waitFor(() => expect(restarts[1]).toEqual({ ref: "demo/app#21" }));
}, { page: () => screen("tasks", "task", "demo/app#21"), first: [handlerOf(fixtureOf("task/restart_ok.json"), (body) => restarts.push(body))] });

// The problems that stop tasks stand above the segment, one row for each cause; a tap lists the tasks and the reason.
const opened = [];
export const Problems = story(["tasks/running.json", "tasks/problems.json"], async (canvas, root) => {
  const found = [...root.querySelectorAll("[data-problem]")];
  expect(found.map((row) => row.dataset.problem)).toEqual(["service:github", "repair:open-pr"]);
  expect(found[0]).toHaveTextContent(/GitHub.*HTTP 503.*since 2026-12-07T14:05:00Z.*waiting: 2/s);
  expect(found[1]).toHaveTextContent(/open PR.*waiting: 1.*repaired by demo\/engine#40/s);
  expect(found[0].compareDocumentPosition(root.querySelector("ion-segment")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  opened.length = 0;
  document.querySelectorAll("ion-action-sheet").forEach((left) => left.remove());   // a story before may leave its own
  await userEvent.click(found[0]);
  const offered = await waitFor(() => {
    const sheet = document.querySelector("ion-action-sheet");
    expect(sheet).not.toBeNull();
    return sheet;
  });
  expect([offered.header, offered.subHeader]).toEqual(["GitHub", "HTTP 503"]);
  expect(offered.buttons.map((one) => one.text)).toEqual(["demo/app#11", "demo/app#12", "Cancel"]);
  offered.buttons[1].handler();
  expect(opened).toEqual([["task", "demo/app#12"]]);
  await offered.dismiss();
}, { page: () => screen("tasks", "tasks", undefined, (...args) => opened.push(args)) });

// A read of the problems that fails says so above the segment and leaves the lists.
export const ProblemsUnread = story("tasks/running.json", async (canvas, root) => {
  await expect(canvas.getByText("the store is locked")).toBeInTheDocument();
  expect(rows(root)).toEqual(["demo/app#11"]);
}, { first: [handlerOf({ route: "GET /api/problems", status: 500, body: { error: "the store is locked" } })] });

// A call no handler answers is an error of the story, not a request to a daemon.
export const UnhandledRoute = {
  render: () => screen("tasks", "tasks"),
  parameters: { msw: { handlers: [] } },
  play: async ({ canvasElement }) => {
    const page = canvasElement.querySelector("main");
    await page.ready;
    expect("failed" in page.dataset).toBe(true);
    expect(page.querySelector(".err")).not.toBeNull();
    expect(rows(canvasElement)).toEqual([]);
  },
};
