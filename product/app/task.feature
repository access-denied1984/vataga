Feature: One task in the app
  The owner decides on a task without reading its journal.

  @doc
  Rule: Before a merge the owner is shown how to make sure
    The app says in plain words what has changed. It shows how the screen looked before and looks now and a link to try it, when the
    task changed something that can be seen. When it did not, the app says so and names what shows the result. The changes of
    the code are always one tap away.

  @doc
  Rule: A remark on a task changes the work, a talk with an agent does not
    A remark reaches every agent that works on the task now or later, and the owner sees
    who has read it and what was answered. A talk with one agent is for
    asking. What was said there can be made a remark, or the answer the agent waits for.

  @doc
  Rule: A remark on a task nobody works on starts no work by itself
    A question is answered. When a change is asked for, the agent asks whether to take it on, and begins after the owner's yes.

  @doc
  Rule: An answer finds the owner
    It stands where the owner wrote. When the owner has left that screen, it is a notice too.

  @doc
  Rule: Remarks stay in the app unless the project says otherwise
    A project can have them repeated in its tracker. It is off by default, because everybody reads a public tracker.

  @doc
  Rule: The app tells who works now
    An agent is named by its model and what it does: one that has ended is not shown as working.
