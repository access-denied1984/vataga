# The app: the design

The design of the new app (#1504, part of #1503). The app will be called Kochet (#1108).

- `mockup.html`: the whole app as one page that can be clicked through. Open it in a browser, or
  [on the site](https://access-denied1984.github.io/vataga/pr-preview/design/). The row at the bottom switches the state shown:
  a decision waits, all goes well, ten decisions, the work stands still, no connection, the first start; night and day.
- `../../../app/`: the parts and the screens in React, seen in Storybook (`npm run storybook` in `app/`). Where they differ from the
  mockup, they are right: a remark on a task that is done or waits for the merge has its place there only.
- `phone/`, `computer/`: the main screens as pictures.
- `functions.md`: what the page, the API and the command line can do today, and where it is in the app.
- `../../../product/app/`: the rules of the app.
- `../../adr/0006-the-app-is-built-before-it-is-installed.md`: how it is built.

The mockup is in Russian, the language it was agreed in. The app has English and Russian. It is a drawing: it is not connected to
the engine, and its code is not a start for the app.

The subscriptions, their limits, the numbers of the report except the count of merged tasks, the second project, the task about the discount in the cart and the tasks of the first start are made
up. The other tasks are of this repository, with their titles translated by hand.

## The screens

| Screen | What it is for |
|---|---|
| Tasks | what waits for the owner, what is worked on, the queue in its order, what was done; each status looks the same |
| A task | what to do, the decision if there is one, who works on it, the remarks of the owner |
| An agent of a task | its steps and a talk with it |
| Agents | who works now; from here the subscriptions with their limits and the roles |
| A role | what it does and how, then the models that do it and when each is taken, then how hard it tries |
| Projects | for each: when to work, what the owner is asked, the code, the tracker, the languages |
| Report | what was merged in a period, what held it up, what was spent |
| Settings, notifications | the look, when to call the owner, machines, access |
| The first start | choose a project, connect a model, give the first task |

## The address

While the current page works, the app stands beside it: `/app/` on the engine, and `app/` on the site a phone opens. The bell, the bot
and the Desktop tab lead to the current page until the last part of #1503 replaces it; then the app takes its address.
