Feature: The tasks in the app
  The owner sees how the work goes and decides what waits for him, on a phone and on a computer.

  @doc
  Rule: What waits for the owner is one status among the others
    Each status has a heading with the number of its tasks, shows the first of them and opens the whole list. The questions of agents
    and the merges that wait for a yes come first, and each row says which of the two it is. Notices are kept apart: they hold nothing up.

  @doc
  Rule: The queue the owner sees is the queue the agents take from
    A task that is added goes to the end. The owner moves it up to have it taken earlier. A task that waits says what it waits for.

  @doc
  Rule: When the work stands still, the app says why and what to do
    The reason stands in the place of the heading, with the one action that ends it.

  @doc
  Rule: There is one pause, and it asks what to do with the agents at work
    They end what they do, or they are interrupted now and go on later. Nothing new is started in any project.

  @doc
  Rule: A new task keeps everything the owner wrote
    The first line is the title, the rest is the text. The task goes into the tracker of the project the owner chose.
