"""The engine as it serves, for the examples of `product/contract/`.

The real core makes its own turns over its own cache, store and journals. Only what is outside is a stand-in: the tracker, the code host, git,
the agents and the clock. A step may change the outside, let time pass, and look at what the owner or the outside can see. It never calls the
engine to make something happen: `test_steps.py` beside this file reads the steps for that.
"""
from concurrent.futures import Future
from types import SimpleNamespace

from vataga import shipped
from vataga.dispatch.adapters.serve import Core
from vataga.engine import api, daemon, settings
from tests.contract.outside import REPOSITORY, Agent, build

TURN = 15       # seconds the clock moves between two turns of the core
RERUN = "make rerun"
SETTINGS = f'''[skills]
adapter = "none"
[repository_defaults.cards]
confirm = "none"
[repositories.{REPOSITORY}]
engine = "new"
tracker = "github:a/b"
merge_without_owner = true
enabled_workflows = ["task", "finding"]
rerun = "{RERUN} {{tests}}"
[repositories.{REPOSITORY}.rules]
paths = ["product/", "tests/bugs/"]
'''
BUG_TEST = "tests/bugs/test_total.py"
EXAMPLE = "product/basket.feature"
BUG_TEXT = "from shop import total\n\n\ndef test_an_empty_basket_costs_nothing():\n    assert total([]) == 0\n"
TEXT_WITH_TEST = f"The total of an empty basket fails.\n\n## Test\n\nFile: `{BUG_TEST}`\n\n```python\n{BUG_TEXT}```\n"


class Inline:
    """A pool that runs what it is given at once, on the caller's thread."""

    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)
        return future

    def shutdown(self, wait=True):
        pass


class Agents(Agent):
    """Agents whose run lasts until `finish`, when its role is one of `busy`."""

    def __init__(self, w):
        super().__init__(w)
        self.busy = set()       # (role, task) whose run goes on

    def poll(self, handle):
        started = next((start[:2] for start in self.starts if start[2] == handle), None)
        return "running" if started in self.busy else super().poll(handle)


class Outside:
    """The tracker, the code host, git and the agents, as a step sees and changes them."""

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "machine.toml").write_text("")
        (folder / "engine.toml").write_text(SETTINGS)
        self.folder, self.time = folder, 1_800_000_000.0
        loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
        self.world, self.engine = build(folder, loaded=loaded)
        self.world.queued, self.world.blockers = [], {}
        self.engine.agent = self.agents = Agents(self.world)

    def task(self, number, blocked_by=()):
        self.world.states[number], self.world.blockers[number] = "open", list(blocked_by)
        self.world.queued.append(number)

    def keeps_at_work(self, role, number):
        """The runs of the role for the task do not end until it `finishes`."""
        self.agents.busy.add((role, number))

    def finishes(self, role, number):
        self.agents.busy.discard((role, number))

    def runs(self, role, number):
        """How often the role was started for the task."""
        return self.agents.runs(role, number)

    def finding(self, with_test=True):
        """The worker of a task notices a bug, the orchestrator has it looked into, and triage confirms it with a test."""
        self.agents.verdicts[("orchestrator", "finding")] = ("investigate", {"outcome": "standalone", "reason": "it is a bug of its own"})
        self.agents.verdicts[("triage", "finding")] = ("confirmed", {
            "cause": "shop.py:3 divides by the count", "reproduction": "the test fails", "reason": "an empty basket is valid",
            "tasks": [{"title": "An empty basket costs nothing", "body": "The total of an empty basket fails.", "size": "s",
                       **({"test": {"path": BUG_TEST, "text": BUG_TEXT}} if with_test else {})}]})
        self.agents.verdicts[("worker", 1)] = ("done", {"noticed": [
            {"location": "shop.py:3", "seen": "the total of an empty basket fails", "why": "an empty basket is valid"}]})
        self.task(1)

    def test_on_target(self, outcome):
        """What the test of the bug does when it is run on the code as it is: `fails`, `passes` or `does not run`."""
        shown = {"fails": "FAILED {} - boom\n", "passes": "PASSED {}\n", "does not run": ""}[outcome]
        self.world.command_run = lambda folder, command: (int(outcome != "passes"), shown.format(f"{BUG_TEST}::test_an_empty_basket_costs_nothing")) \
            if command.startswith(RERUN) else (0, "")

    def filed(self):
        """The texts of the tasks the engine filed."""
        return [body for _title, body in self.world.filed.values()]

    def bug_task(self, number, does):
        """A task whose text holds the test of its bug; its worker `keeps` the test, `changes` it or `leaves out` the file."""
        self.task(number)
        self.world.task_bodies[number] = TEXT_WITH_TEST
        self.world.rules_base = {}
        self.world.rules_head = {"shop.py": "mended\n", **{"keeps": {BUG_TEST: BUG_TEXT}, "leaves out": {},
                                                         "changes": {BUG_TEST: BUG_TEXT.replace("== 0", "is not None")}}[does]}

    def example_task(self, number, does):
        """A task with an example that is not built yet; its worker `turns` it on or `leaves` it off."""
        off = f"Feature: The basket\n\n  @target @task-{self.world.parents.get(number, number)}\n  Scenario: An empty basket costs nothing\n    Given an empty basket\n"
        self.task(number)
        self.world.rules_base = {EXAMPLE: off}
        self.world.rules_head = {"shop.py": "changed\n", EXAMPLE: off if does == "leaves" else off.replace("@target ", "")}

    def split(self, number, parts):
        """The task was split and closed; the example is still its own, the work is its parts'."""
        self.world.states[number], self.world.members[number] = "closed", parts
        for part in parts:
            self.world.parents[part], self.world.states[part], self.world.blockers[part] = number, "open", []

    def is_done(self, number):
        self.world.states[number] = "closed"

    def names_no_rerun(self):
        file = self.folder / "engine.toml"
        file.write_text("".join(line for line in file.read_text().splitlines(keepends=True) if not line.startswith("rerun ")))
        self.engine.loaded = settings.load(None, machine_file=self.folder / "machine.toml", shipped=shipped.DIR)

    def merged(self, number):
        return any(pr.state == "merged" and pr.branch.startswith(f"feat/sp-{number}/") for pr in self.world.prs.values())

    def told(self, role, subject):
        """What each start of the role was told, the first start first."""
        return [prompt for one, about, prompt in self.agents.prompts if (one, about) == (role, subject)]

    def damage_record(self, number):
        """A line in the middle of the task's journal is no longer what the engine wrote, as after a fault of the disk."""
        [file] = (self.folder / "state").rglob(f"journal/{REPOSITORY}/{number}.jsonl")
        lines = file.read_text().splitlines(keepends=True)
        file.write_text("".join([*lines[:1], "{damaged\n", *lines[2:]]))

    def pull_request(self, number):
        return next((pr for pr in self.world.prs.values() if pr.state == "open" and pr.branch.startswith(f"feat/sp-{number}/")), None)

    def started_from(self, number):
        """The branch or target the work of the task was started from."""
        return next((base for branch, base in self.world.started_from.items() if branch.startswith(f"feat/sp-{number}/")), None)


SERVING = (Core,)       # what may serve a machine: another implementation is added here, and passes every example, before a machine can choose it


class Engine:
    """What serves the machine, over `outside`, from its start on."""

    def __init__(self, outside, serving):
        self.outside, self.log, self.down = outside, [], None
        make = dict(state=outside.folder / "state", connect=lambda loaded, repository: outside.engine, clock=lambda: outside.time,
                    log=self.log.append, pool=Inline())
        self._core = serving(outside.folder / "machine.toml", machine_check=lambda *args: {}, **make)
        self._front = daemon.Daemon(outside.folder / "machine.toml", **make)
        self._run(self._core.start)

    def _run(self, action):
        """An engine that dies serves nothing from then on: `down` says of what."""
        try:
            action()
        except Exception as error:
            self.down = f"the engine is down: {error!r}"

    def up(self):
        return self.down is None

    def says(self):
        """What a failed step shows of the engine: that it is down, else the last lines of its log."""
        return self.down or self.log[-3:]

    def pass_time(self, seconds, until=lambda: False):
        """The engine makes its turns for `seconds`, or `until` holds. Whether it does."""
        end = self.outside.time + seconds
        while not until():
            if self.outside.time >= end:
                return False
            self.outside.time += TURN
            if self.down is None:
                self._run(self._core.tick)
        return True

    def _shown(self, path):
        try:
            status, found = api.ROUTES[("GET", path)](SimpleNamespace(daemon=self._front, loaded=self._front.loaded), {}, {}, b"")
        except Exception as error:
            raise AssertionError(f"{path} does not answer: {error!r}") from error
        assert status == 200, found
        return found

    def task_row(self, number):
        """The row of the task on the owner's page, or None."""
        return next((row for row in self._shown("/api/tasks") if row["number"] == number), None)

    def inbox(self):
        """What the owner's inbox holds."""
        return self._shown("/api/inbox")

    def close(self):
        self._core.shutdown()
