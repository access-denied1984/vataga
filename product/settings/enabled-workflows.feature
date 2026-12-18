Feature: The workflows a repository runs
  `enabled_workflows` lists the workflows the daemon runs for a repository. A repository may set its own list, also when
  it changes a workflow of its own in `repositories.<r>.workflows`; without one it runs those of `repository_defaults`.

  Rule: A repository lists the workflows it runs, also when it changes one of them

    @target @task-1152
    Scenario: A repository that changes a workflow runs the list of its own
      Given the machine's settings change the workflow "task" of repository "acme/app"
      And they list "task" and "finding" in the enabled_workflows of repository "acme/app"
      When the settings of repository "acme/app" are loaded
      Then repository "acme/app" runs the workflows "task" and "finding"

    @target @task-1152
    Scenario: A repository with no list of its own runs the list of repository_defaults
      Given the machine's settings list "task" and "mention" in repository_defaults.enabled_workflows
      And they list "task" in the enabled_workflows of repository "acme/app"
      When the settings of repository "acme/other" are loaded
      Then repository "acme/other" runs the workflows "task" and "mention"

    @target @task-1152
    Scenario: The list of a repository's own settings wins over the machine's list for every repository
      Given the machine's settings list "task" and "mention" in repository_defaults.workflows
      And the settings of repository "acme/app" list "task" and "finding" in repositories.acme/app.enabled_workflows
      When the settings of repository "acme/app" are loaded
      Then repository "acme/app" runs the workflows "task" and "finding"

    @target @task-1152
    Scenario: The daemon looks only for the references of the workflows a repository runs
      Given the machine's settings list "task" and "mention" in repository_defaults.enabled_workflows
      And they list "task" in the enabled_workflows of repository "acme/app"
      When the daemon polls repository "acme/app"
      Then it does not read the mentions of repository "acme/app"

  Rule: The old list `repository_defaults.workflows` is still read

    @target @task-1152
    Scenario: A machine's old list wins over the shipped one
      Given the machine's settings list "task" and "mention" in repository_defaults.workflows
      When the settings of repository "acme/app" are loaded
      Then repository "acme/app" runs the workflows "task" and "mention"
      And the load says once that repository_defaults.workflows is read as repository_defaults.enabled_workflows

    @target @task-1152
    Scenario: Setting the new list from the settings page replaces the old one
      Given the machine's settings list "task" and "mention" in repository_defaults.workflows
      When the owner sets repository_defaults.enabled_workflows to "task" and "finding" on the settings page
      Then the machine's settings list "task" and "finding" in repository_defaults.enabled_workflows
      And they hold no repository_defaults.workflows

    @target @task-1152
    Scenario: Resetting the new list from the settings page removes the old one
      Given the machine's settings list "task" and "mention" in repository_defaults.workflows
      When the owner resets repository_defaults.enabled_workflows on the settings page
      Then the machine's settings hold no repository_defaults.workflows
      And repository "acme/app" runs the workflows of the shipped settings

  Rule: A wrong list stops the load

    @target @task-1164
    Scenario: A name that is no workflow stops the load
      Given the machine's settings list "task" and "tsak" in the enabled_workflows of repository "acme/app"
      When the settings of repository "acme/app" are loaded
      Then the load stops naming repositories.acme/app.enabled_workflows and "tsak"

    @target @task-1164
    Scenario: A list in the table of a repository's own workflows names the key of the list
      Given the machine's settings list "task" in the workflows of repository "acme/app"
      When the settings of repository "acme/app" are loaded
      Then the load stops naming repositories.acme/app.enabled_workflows

    @target @task-1152
    Scenario: The old list and the new one in one file stop the load
      Given the machine's settings list "task" in repository_defaults.workflows
      And they list "task" and "finding" in repository_defaults.enabled_workflows
      When the settings of repository "acme/app" are loaded
      Then the load stops naming repository_defaults.workflows and repository_defaults.enabled_workflows

    @target @task-1164
    Scenario: A name in repository_defaults that one repository defines is kept
      Given the machine's settings define the workflow "nightly" of repository "acme/app"
      And they list "task" and "nightly" in repository_defaults.enabled_workflows
      When the settings of repository "acme/other" are loaded
      Then repository "acme/other" runs the workflows "task"
      And repository "acme/app" runs the workflows "task" and "nightly"
