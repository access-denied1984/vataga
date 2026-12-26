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
  question: { answer: "Send", choose: "Choose an answer", own: "Answer in my own words", ownPlaceholder: "What the agent should do", advised: "The agent's advice", ask: "Ask the agent" },
  merge: {
    over: "Done", title: (branch: string) => `Merge into the main branch (${branch})?`, sure: "How to make sure", before: "Before", after: "Now", pictures: "Before and now", close: "Close", tryIt: "Open the trial version",
    tryText: "With this change, before it is merged", changes: "See the changes", merge: "Merge", back: "Return the work", what: "What to correct", send: "Send",
  },
  remarks: {
    title: "Remarks", label: "A remark on the task", placeholder: "What to mind in this task", add: "Add", yes: "Yes, take it on", no: "No", idlePlaceholder: "Ask, or say what to change",
    idleHint: "Nobody works on it now. A question is answered; before a change the agent asks you.",
  },
  task: { agents: "Agents", write: "Write", what: "What to do", plan: "Plan", actions: "Actions", journal: "Journal", journalText: "All that happened with the task", open: (name: string) => `Open in ${name}`, stop: "Stop the task", stopText: "What the agents saved in the branch stays", stopSure: "Stop the task?", stopYes: "Stop", keep: "Do not stop",
    restart: "Start again", restartText: "What to do with what is written already?", fresh: "Begin anew", freshText: "On a new branch; the old one stays", old: "Go on from what is written", oldText: "On the same branch", cancel: "Do not start" },
  agents: {
    title: "Agents", working: (n: number, of: number) => `${n} of ${of} work`, nobody: "Nobody works now", nobodyText: "Agents appear here when they take a task from the queue.", now: "At work now", write: "Write",
    parallel: "Agents at once", parallelText: "How many tasks go on at the same time", fewer: "Fewer agents", more: "More agents", setUp: "Set up", roles: "Roles", rolesText: "What to do, how, and with which models", models: "Subscriptions and limits", enough: "The limits are enough",
  },
  agent: {
    back: "To the task", now: "Now", result: "The result", talk: "Talk", you: "You", label: "Message to the agent", placeholder: "Write to this agent", hint: "The agent answers. To change the work, make a remark of it.", send: "Send",
    steps: "Steps", did: "What it did", noSteps: "No steps are recorded.", role: (name: string) => `The role "${name}"`, roleText: "Which models do it and by what instruction",
  },
  roles: { title: "Roles", text: "A role is a job for a model: what to do and how to work", back: "Agents" },
  role: {
    back: "Roles", does: "What to do and how", own: "Add your own", ownText: "In your words, in any language", ownHint: "The model reads it together with the shipped instruction.", ownExample: "For example: add no new settings without my yes", onComputer: "It is changed on the computer",
    skills: "Skills", skillsText: "Ways of working the model is taught for this role", none: "None", instruction: "Shipped instruction", instructionText: "The full text for the model", instructionHint: "What the model reads before each task.",
    models: "Which models do it", next: "Taken next", nobody: "Nobody would take it now: there is no open model whose condition holds.", first: "Which is taken first", firstLeft: "The one with most left", firstLeftText: "The limits are spent evenly", firstList: "In my order", firstListText: "The next is taken when the first is out of its limit",
    add: "Add a model", addText: "One subscription can be taken several times: Sonnet always, Opus after the work was returned twice.", when: "When it is taken", remove: "Take out of the role", removed: "Taken out", putBack: "Put back", addYes: "Add", replace: "Another model instead", replaceYes: "Replace", source: "Subscription and limits", hard: "How hard to try", effort: "How much to think",
    efforts: [{ id: "less", label: "Less", detail: "Quicker and cheaper" }, { id: "usual", label: "As usual" }, { id: "more", label: "More", detail: "Longer and dearer" }], tries: "Attempts", triesText: "Then you are asked", fewer: "Fewer attempts", more: "More attempts", done: "Done", close: "Close", save: "Save",
    sort: { list: "Models in order", move: "Move", first: "Make it the first", higher: "Higher", lower: "Lower", remove: "Take out of the role" },
  },
  models: {
    title: "Subscriptions and limits", text: "The bar shows how much is left", back: "Agents", connected: "Connected", connect: "Connect a model", left: "Left", spare: "Spare", spareHours: "For 5 hours", spareWeek: "For the week", less: "Less", more: "More",
    spareText: "When this much is left, the agents go over to another model. The spare is for yourself.", work: "Work", pause: "Pause", roles: "Roles", noRoles: "Nobody yet. Add it to the list of a role.", offers: "Models", actions: "Actions", signIn: "Sign in again",
    addOffer: "Add a model", addOfferText: "A model of this subscription that is not in the list", offerName: "Name of the model", add: "Add",
    signInText: "When the access was withdrawn or the password changed", disconnect: "Disconnect", disconnectSure: (name: string) => `Disconnect ${name}?`, disconnectText: (n: number) => (n ? `It leaves ${count(n, "role", "roles")}. The agents go on with the other models.` : "No role uses it."), keep: "Keep it",
    unread: "The limits cannot be read", unreadText: "The subscription is closed until the engine knows how much is left. After a sign-in it opens by itself.", without: "Work without it", done: "Done",
  },
  all: { title: "All tasks", text: "Search, epics, what was done before, what the agents noticed" },
};
export type Words = typeof en;
