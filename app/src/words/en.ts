const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export const en = {
  nav: { label: "Sections", tasks: "Tasks", agents: "Agents", projects: "Projects", report: "Report", home: "kochet, to the tasks", notices: "Notifications", settings: "Settings", waiting: (n: number) => `${n} waiting` },
  head: {
    need: "You are needed", needText: (n: number) => (n === 1 ? "" : `${count(n, "decision waits", "decisions wait")} for you`),
    run: "Work goes on", runText: "Nothing waits for you.", soon: "About to begin", soonText: "The agents are about to take a task from the queue.",
    done: "All done", doneText: "The queue is empty.", stopped: "Work stands still", stoppedText: (minutes: number) => `Nothing new has begun for ${count(minutes, "minute", "minutes")}.`,
    paused: "Paused", pausedSoft: "The agents end their step and stop.", pausedHard: "The agents are stopped.",
    offline: "No connection", offlineText: (at: string) => `The engine does not answer. This is how it was at ${at}.`, allProjects: "All projects", chooseProject: "Show the project",
  },
  groups: { need: "Waiting for a decision", failed: "Did not work", run: "In work", interrupted: "Interrupted", interruptedNote: "Goes on after the pause", mentions: "You were mentioned", held: "Wait for the repair", queue: "Queue", done: "Done today", more: (n: number) => `${n} more`, queueEmpty: "Empty. Add a task, and the agents take it." },
  status: { need: "Waits for a decision", run: "In work", queue: "In the queue", done: "Done", failed: "Did not work" },
  queue: { list: "Queue", move: "Move", first: "Make it the first", higher: "Higher", lower: "Lower", remove: "Take out of the queue", removed: "Taken out", putBack: "Put back",
    lost: (n: number) => `${count(n, "task", "tasks")} will not be taken`, lostText: "In the queue, but already closed", add: "Add a task", agents: "Agents at once", fewer: "Fewer agents", more: "More agents" },
  pause: { button: "Pause", resume: "Go on", title: "Pause", text: (n: number) => `${count(n, "agent works", "agents work")} now.`, soft: "Let them end", softText: "They end their step, nothing new begins", hard: "Interrupt now", hardText: "What is written is kept, the step is done again later", cancel: "Do not pause" },
  problem: { label: "The reason", waiting: (n: number) => `${count(n, "task waits", "tasks wait")} for this.` },
  all: { title: "All tasks", text: "Search, epics, what was done before, what the agents noticed" },
};
export type Words = typeof en;
