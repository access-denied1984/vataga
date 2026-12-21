Feature: The answer to a saved setting
  `PUT /api/settings` writes keys into the machine's engine.toml and answers with the settings the screen shows again. The
  whole view is about 4 MB (the workflows alone are 3.7 MB), so a write answers with the sections it is asked for, not with
  every section: a screen of one section gets a few kilobytes back.

  Rule: A write answers with the sections it names in `read`

    @target @task-settings-read
    Scenario: A write that names the queue section gets that section back
      Given the machine's settings hold queue.parallel = 1
      When the owner saves queue.parallel = 2 with read ["queue"]
      Then the answer holds the section "queue" and no other
      And the answer's read is ["queue"]
      And the answer shows queue.parallel = 2 with the new version

    @target @task-settings-read
    Scenario: A write that names the roles section also gets the providers and the roles it shows
      When the owner saves roles.worker.rounds = 4 with read ["roles"]
      Then the answer holds the section "roles" and no other
      And the answer holds the providers and the roles

    @target @task-settings-read
    Scenario: A write that names several sections gets each of them
      When the owner saves look.theme = "github" with read ["look", "queue"]
      Then the answer holds the sections "look" and "queue" and no other

  Rule: A write that names no section gets the sections of the keys it changed

    @target @task-settings-read
    Scenario: A write without read gets the section of each key it set or reset
      When the owner saves look.theme = "github" and resets queue.schedule with no read
      Then the answer holds the sections "look" and "queue" and no other
      And the answer's read is ["look", "queue"]

  Rule: A section the settings do not have is refused, and nothing is written

    @target @task-settings-read
    Scenario: A write that names an unknown section is refused before it writes
      When the owner saves queue.parallel = 2 with read ["nosuch"]
      Then the write is refused with 400 on "read"
      And queue.parallel is not changed in the machine's settings

  Rule: The Settings screen asks for the sections it shows

    @target @task-settings-read
    Scenario: The queue page saves with read ["queue"] and shows the answer
      Given the Settings screen shows the queue page
      When the owner changes queue.parallel to 2
      Then the screen sends read ["queue"] with the change
      And the queue page shows queue.parallel = 2
