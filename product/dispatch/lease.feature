Feature: A task is stepped under a lease
  A task is stepped only by the executor that holds its lease. A lease lasts `lease.ttl` seconds and is renewed while
  its task is held; one that expires returns its task (docs/adr/0015-work-is-pulled-under-a-lease.md).

  Rule: One executor holds a task at a time

    @target @task-core-lease
    Scenario: Two executors that ask for one ready task
      Given task 1 is ready
      When the executors alpha and beta ask for work at once
      Then one of them holds the lease of task 1
      And the other was given nothing for task 1
      And the store holds one lease of task 1

    @target @task-core-lease
    Scenario: A renewal keeps the lease while its run goes on
      Given alpha holds the lease of task 1 and its worker runs
      When three times the lease's ttl pass
      Then alpha still holds the lease of task 1
      And no other executor was given task 1

    @target @task-core-lease
    Scenario: A core started again takes back the leases of its machine at once
      Given the core of alpha holds the leases of tasks 1 and 2 under its epoch 7
      When the core of alpha is killed and started again under its epoch 8
      Then it holds the leases of tasks 1 and 2 at once, under its epoch 8
      And the leases of tasks 1 and 2 did not expire meanwhile

    @target @task-core-lease
    Scenario: A renewal with a generation that is not the holder's is lost
      Given alpha holds the lease of task 1 with the generation (1, "alpha", 5)
      When beta renews task 1 with the generation (1, "alpha", 4)
      Then beta is told it lost task 1
      And alpha still holds the lease of task 1

  Rule: A hub whose store was lost grants nothing until the leases could be renewed

    @target @task-fleet-pull
    Scenario: A hub that made its store again lets the runners renew first
      Given the runner beta holds the lease of task 1 with the generation (1, "alpha", 5)
      And the store of the hub alpha is removed and a new core starts on alpha
      When task 1 is ready on alpha within the lease's ttl
      And beta renews task 1 with the generation (1, "alpha", 5)
      Then beta holds the lease of task 1
      And alpha took no lease of task 1

  Rule: A lease that expires returns its task

    @target @task-fleet-pull
    Scenario: A machine gone with a task gives it back when its lease expires
      Given the hub alpha and the runner beta are on for the repository
      And beta holds the lease of task 1 and pushed its branch
      When beta goes away for longer than the lease's ttl
      Then task 1 is ready again
      And alpha takes task 1 and continues it from its pushed branch
      And the inbox holds no question of task 1

    @target @task-fleet-pull
    Scenario: A machine that comes back after its lease was given away stops its runs of the task
      Given beta held the lease of task 1 and its worker runs on beta
      And alpha took task 1 after the lease expired
      When beta can reach the hub again and renews its leases
      Then beta is told it lost task 1
      And the worker of task 1 on beta is stopped
      And beta writes nothing in the journal of task 1

    @target @task-fleet-pull
    Scenario: A write of a lease that was given away is refused
      Given alpha took task 1 after the lease of beta expired
      When beta's step of task 1 pushes its branch
      Then the writer refuses the push as superseded
      And the remote branch of task 1 is as alpha left it

    @target @task-fleet-pull
    Scenario: The settings that asked about a lost machine are refused
      Given the machine's settings set hub.on_lost = "ask"
      When the settings are loaded
      Then they are refused with "hub.on_lost is gone: a lease that expires returns its task (docs/adr/0015-work-is-pulled-under-a-lease.md)"

  Rule: The hub and a runner take a lease the same way

    @target @task-fleet-pull
    Scenario: A repository a runner is on for is pulled and its tasks are leased to the runner
      Given the hub alpha and the runner beta are on for the repository app
      And the settings of app say core = "pull"
      When task 1 of app is ready and only beta has a free slot
      Then beta holds the lease of task 1 and steps it
      And the writer of app has raised its fence to the lease's generation

    @target @task-fleet-pull
    Scenario: The hub's executor takes its tasks from the same leases as a runner
      Given the hub alpha and the runner beta are on for the repository
      And tasks 1 and 2 are ready
      When alpha and beta each have one free slot
      Then each of them holds one lease
      And the leases are rows of the hub's store with the executors alpha and beta

  Rule: A runner without the hub starts no step after its lease

    @target @task-fleet-pull
    Scenario: A runner that cannot reach the hub finishes its step and starts no other
      Given beta holds the lease of task 1 and a step of task 1 is in flight
      When the hub cannot be reached
      Then the step of task 1 ends
      And beta starts no step of task 1 after the lease's until
      And the worker of task 1 on beta still runs

    @target @task-fleet-pull
    Scenario: A runner whose hub answers again goes on with its lease
      Given beta could not reach the hub for longer than the lease's ttl
      And nobody took task 1 meanwhile
      When the hub answers again
      Then beta renews the lease of task 1 and steps it

    @target @task-fleet-pull
    Scenario: A runner does not look for work by itself
      Given the machine's settings set hub.fallback = "all"
      When the settings are loaded
      Then they are refused with "hub.fallback is gone: a lease that expires returns its task (docs/adr/0015-work-is-pulled-under-a-lease.md)"
