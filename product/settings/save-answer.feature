Feature: The answer to a saved setting
  `PUT /api/settings` writes keys into the machine's engine.toml. It used to answer with the whole settings view, about
  4 MB (the workflows alone are 3.7 MB), whatever the write changed. A write now answers with the sections of the keys it
  changed, and the Settings screen puts them in place of those sections in what it already holds. The request is as before:
  `{version, repository?, set?, reset?}`.

  Rule: A write answers with the sections of the keys it set or reset

    @target @task-settings-read
    Scenario: A write of one queue key gets the queue section back and no other
      Given the machine's settings hold queue.parallel = 1
      When the owner saves queue.parallel = 2
      Then the answer holds the section "queue" and no other
      And the answer's read is ["queue"]
      And the answer shows queue.parallel = 2 with the new version

    @target @task-settings-read
    Scenario: A write of keys of two sections gets both, in the order of their names
      When the owner saves look.theme = "github" and resets queue.schedule
      Then the answer holds the sections "look" and "queue" and no other
      And the answer's read is ["look", "queue"]

    @target @task-settings-read
    Scenario: A write that sets or resets no key gets the version of the file and no section
      When the owner saves with no key set or reset
      Then the answer's read is []
      And the answer holds no section and the version of the file

    @target @task-settings-read
    Scenario: A write of one queue key answers in a few kilobytes
      When the owner saves queue.parallel = 2
      Then the answer is less than 50 KB

  Rule: The providers and roles sections carry their state, as their reads do

    @target @task-settings-read
    Scenario: A write of a roles key also gets the providers and the roles
      When the owner saves roles.worker.rounds = 4
      Then the answer holds the section "roles" and no other
      And the answer holds the providers and the roles

    @target @task-settings-read
    Scenario: A write of a providers key also gets the providers and not the roles
      When the owner saves providers.claude.config_dir = "~/.claude"
      Then the answer holds the section "providers" and no other
      And the answer holds the providers and not the roles

  Rule: A write to another machine answers as that machine does

    @target @task-settings-read
    Scenario: The hub's write of its own settings answers with the sections of its keys
      Given a hub machine "alpha"
      When the owner saves queue.parallel = 2 on machine "alpha"
      Then the answer's read is ["queue"]

    @target @task-settings-read
    Scenario: The answer of a runner of an older version is relayed as the runner gives it
      Given a hub machine "alpha" and a runner "beta" whose version answers a write with the whole view
      When the owner saves queue.parallel = 2 on machine "beta"
      Then the answer is the whole view the runner gave

  @doc
  Rule: The Settings screen puts the answer's sections in place of its own
    The screen drops the sections whose first segment is in the answer's `read` and the tables whose path starts with a name
    in `read`, adds the answer's, takes the answer's version, and replaces `providers` and `roles` only when the answer holds
    them; what it read of other sections stays, so a search over every section still finds every key. `read` is what lets a
    section that came back empty (the last repository reset) replace the old one. The request is the same as before. The
    stories check it: `SavedSection`, `SavedRoles` and `SavedFromSearch` (stories/settings.stories.js: a search, a save from its
    results, then a search of another section); `SavedFromSearch` is tagged `!test` until the task makes it pass.

    A write can change state outside its sections: a roles or repositories write changes which roles use a provider, a
    providers write changes the picks of the roles. A screen that holds those shows them as they were until the `settings`
    event reads the page again.
