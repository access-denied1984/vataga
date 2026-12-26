# What can be done today, and where it is in the app

Made from the routes of `vataga/engine/api.schema.json`, the commands of `vataga/cli.py` and the screens of `vataga/web/`.
"Engine" says whether the engine can do it for the app today: **yes**, **in part**, or **no** (it needs work in the engine first).
The numbers in brackets are the items of #1555.

## Tasks

| Function | Today | In the app | Engine |
|---|---|---|---|
| See what waits for the owner | `GET /api/inbox`, `engine inbox` | Tasks, "Waiting for a decision" | yes |
| See what is worked on, queued, done, stopped | `GET /api/tasks`, `engine tasks` | Tasks, a group for each | yes |
| See why the work stands still | `GET /api/problems` | Tasks, the heading; the task that waits | yes |
| Answer a question by an option or in own words | `POST /api/answer`, `engine answer` | the task | yes |
| Allow a merge, or return the work with a remark | `POST /api/answer` | the task | yes |
| Take a merge back within five seconds | none | the task | no |
| See pictures of the result and try it before a merge | none | the task, "How to make sure" | no |
| Change the order of the queue | `PUT /api/queue` | Tasks, "Queue" | yes |
| Add a task or an epic to the queue, take it out | `POST`, `DELETE /api/queue/tasks` | "Add a task", the menu of a row | in part (1) |
| See the open tasks that are not in the queue | none | "Add a task" | no |
| Write a new task | none | "Add a task", "New task" | no (8) |
| Stop a task | `POST /api/task/stop`, `engine stop` | the task | yes |
| Start a stopped task again, on a new or the old branch | `POST /api/task/restart`, `engine restart` | the task | yes |
| Try a failed step again at once | `engine answer` with `retry` | the task | in part (6) |
| Add a remark every agent of the task takes into account | none | the task, "Remarks" | no (9) |
| Read the journal of a task | `GET /api/task` | the task, "Journal" | yes |
| Move a task to the workflow the settings hold now | `POST /api/repin`, `engine repin` | not drawn, see below | yes |
| Pause everything: let the agents end, or interrupt them | `PUT /api/queue` (`mode`), `engine stop --all` | "Pause" | in part (4) |
| Publish the review of somebody else's pull request | `POST /api/answer` | the task | yes |
| See where the owner was mentioned | `GET /api/inbox` | Tasks, "You were mentioned" | yes |
| Decide on what an agent noticed | `POST /api/answer`, `engine finding` | Tasks, "Findings" | in part |
| Answer from Telegram | `POST /api/answer-tap` | Telegram | yes |
| See changes without a reload | `GET /api/events` | every screen | yes |

## Agents, roles, subscriptions

| Function | Today | In the app | Engine |
|---|---|---|---|
| See who works now, on which model | `GET /api/tasks`, without the model | Agents | in part |
| See the steps of an agent | none | the agent | no (10) |
| Write to an agent | `POST /api/chat`, `engine chat` | the agent | in part (2) |
| How many agents at once | `PUT /api/queue` (`parallel`) | Agents | yes |
| Limits of the subscriptions | `GET /api/providers`, `engine providers` | Agents, "Subscriptions and limits" | yes |
| What to leave of a limit | `PUT /api/settings` | the subscription | yes |
| Pause a subscription | `PUT /api/settings`, local models only | the subscription | in part (5) |
| Stop the runs on a local model | `POST /api/providers/{p}/stop-runs` | not drawn, see below | yes |
| Open a model again that was held after a refusal | `engine providers release` | the subscription, not drawn | no |
| Which subscription is taken first | `model_rules` in the settings file | the role | in part (3) |
| Connect a subscription, a key or a local model | the settings file | "Connect a model" | no (7, 11) |
| Sign in again | a terminal on the server | the subscription | no (11) |
| The models of a role and their order | `PUT /api/settings` | the role | yes |
| When a model is taken | an expression in the settings file | the role, chosen from a list | in part (3) |
| Two models of one subscription in a role | `PUT /api/settings` | the role | yes |
| The instruction of a role | `GET`, `PUT`, `DELETE /api/roles/{name}/instruction` | the role | yes |
| Own words beside the shipped instruction | none | the role, "Add your own" | no |
| Effort, attempts, skills of a role | `PUT /api/settings` | the role | yes |

## Projects

| Function | Today | In the app | Engine |
|---|---|---|---|
| Connect a project | the settings file | "Connect a project" | no (7) |
| When to work, how many tasks at once | `PUT /api/queue/repositories/{name}` | the project | yes |
| What the owner is asked | `PUT /api/settings` | the project, only from the computer | yes |
| Main branch, checks, how to merge | `PUT /api/settings` | the project, "Code" | yes |
| Tracker and statuses | `PUT /api/settings` | the project, "Tracker" | yes |
| Hear of changes at once | `engine webhook` | the project, "Tracker" | no |
| Repeat the owner's remarks in the tracker (off by default) | none | the project, "Tracker" | no |
| Languages | `PUT /api/settings` | the project | yes |
| The steps of a task, to look at | `engine scheme show` | the project, "How a task goes" | no |

## Report, settings, machines

| Function | Today | In the app | Engine |
|---|---|---|---|
| Report of a period | `GET /api/report`, `engine report` | Report | yes |
| Theme, text size, language | `GET /api/look`, `PUT /api/settings` | Settings, "Look" | in part |
| Which screen opens first | none | Settings, "Look" | no |
| Telegram, quiet hours, digest | `PUT /api/settings` | Settings, "Notifications" | yes |
| Connect Telegram, send a trial message | the settings file | Settings, "Notifications" | no |
| Search the settings | the settings page | Settings | yes |
| Machines: list, add, update, remove, their projects | `/api/machines...`, `machine ...` | Settings, "Machines" | yes |
| The settings of another machine | `/api/machines/{m}/settings` | not drawn, see below | yes |
| Make a machine the hub | `POST /api/hub/promote`, `hub promote` | command line | yes |
| Open the app from the internet | `engine funnel` | Settings, "Access" | no |
| Sign in from a phone | `POST /api/session` | Telegram signs the owner in | yes |
| Version, update now, restart | `vataga update`, `GET /health` | Settings, "Engine" | in part |
| Check the engine | `GET /health` | Settings, "Engine" | in part |
| Writes to the tracker that have no answer yet | `GET /api/writes`, `engine writes` | Settings, "Engine" | yes |

## Not drawn

The engine can do these, and the mockup has no place for them. None is dropped: each gets its place in the design of the part it
belongs to.

- moving a task to the workflow the settings hold now;
- the recheck of the open write operations (`POST /api/writes/recheck`);
- opening a held model again;
- stopping the runs on a local model;
- the settings of another machine.

These stay on the command line only, because they are for setting up or for finding a fault in the engine: `engine core`, `install`,
`setup`, `endpoint`, `step`, `facts`, `tracker`, `role-probe`, `adapter`, `tools`, `isolation`, `scheme check`, `finding add`, `settings show`, `open`, `hub status`, `run-until`, `hook`,
`path`.
