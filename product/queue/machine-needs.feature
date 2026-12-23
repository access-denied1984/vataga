Feature: What the machine needs
  The engine checks what the runs need, mends it by the command of the settings, and tells the owner once when it cannot
  (docs/adr/0025-the-machine-is-kept-ready.md).

  Rule: What is missing is mended before a task fails on it

    @target @task-needs
    Scenario: Missing skills are installed and the task is worked
      Given the skills of the worker are not installed
      And the settings hold a command that installs them
      When the daemon steps task 1 until it waits
      Then the command was run 1 time
      And the worker of task 1 was run 1 time
      And the inbox holds no question of task 1

    @target @task-needs
    Scenario: What passes its check is left alone
      Given the skills of the worker are installed
      When the engine starts
      Then no command that installs was run

    @target @task-needs
    Scenario: The public page cannot write a command that mends
      When the public listener is sent another command for the need "skills"
      Then it is refused, and the settings are as before

  Rule: What cannot be mended is one problem of the machine

    @target @task-needs
    Scenario: Five tasks that miss the same skills give one notice
      Given the skills of the worker are not installed and the command that installs them fails
      And 5 tasks need them
      When the daemon steps the tasks until they wait
      Then the inbox holds 1 notice, and it says that 5 tasks wait
      And no worker was started

    @target @task-needs
    Scenario: A Python that does not start in the isolation is found before the worker
      Given the Python of the worker starts on the machine and not in the isolation
      When the engine checks what the machine needs
      Then the inbox holds 1 notice that names the Python
