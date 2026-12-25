"""The engine as it serves, for the examples of `product/contract/`.

The real core makes its own turns over its own cache, store and journals. Only what is outside is a stand-in: the tracker, the code host, git,
the agents and the clock. A step may change the outside, let time pass, and look at what the owner or the outside can see. It never calls the
engine to make something happen: `test_steps.py` beside this file reads the steps for that.
"""
import re
import sys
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
BUG_TEXT = "from cart import total\n\n\ndef test_an_empty_basket_costs_nothing():\n    assert total([]) == 0\n"
TEXT_WITH_TEST = f"The total of an empty basket fails.\n\n## Test\n\nFile: `{BUG_TEST}`\n\n```python\n{BUG_TEXT}```\n"

FILING = f'''
[repositories.{REPOSITORY}.task_filing]
parser = "steps"
'''
FILING_CONTRACT = f'''
[repositories.{REPOSITORY}.task_filing.contract."a plan"]
holds = "steps > 0"
says = "the task has no plan"
[repositories.{REPOSITORY}.task_filing.contract."a small plan"]
holds = "steps <= 4"
says = "the plan has {{steps}} steps, and a task has at most 4"
[repositories.{REPOSITORY}.task_filing.contract."a plan that can be read"]
holds = "unread == ''"
says = "{{unread}}"
[repositories.{REPOSITORY}.task_filing.contract."one size"]
holds = "size != ''"
says = "the task has no size label, or more than one"
[repositories.{REPOSITORY}.task_filing.contract."a size that fits"]
holds = "steps == 0 || size == '' || (size == 's' && steps == 1) || (size == 'm' && steps > 1)"
says = "the size {{size}} does not fit a plan of {{steps}} steps"
'''
IN_THE_QUEUE = '''
[workflows.task.nodes."filing contract"]
notice = false
'''
ON_THE_TASK = '''
[workflows.task]
start = "filing"
[workflows.task.nodes.filing]
kind = "xor"
next = "filing contract"
[workflows.task.edges."filing: broken"]
from = "filing"
to = "tell the author"
when = "!filing_kept"
[workflows.task.nodes."tell the author"]
kind = "action"
do = "comment"
args = { text = "This task is not started yet:", why_from = "filing_problems" }
passes = ["ok"]
next = "filing contract"
[workflows.task.nodes."filing contract"]
notice = false
'''
ASKED = '''
[repository_defaults.questions.authorities]
"a broken contract" = "approval"
[workflows.task.nodes."filing contract"]
disabled = true
[workflows.task]
start = "filing"
[workflows.task.nodes.filing]
kind = "xor"
next = "taking"
[workflows.task.edges."filing: broken"]
from = "filing"
to = "a broken contract"
when = "!filing_kept"
[workflows.task.nodes."a broken contract"]
kind = "ask"
text = "The task breaks the filing contract."
why_from = "filing_problems"
options = ["start anyway", "stop"]
[workflows.task.edges."a broken contract: start anyway"]
from = "a broken contract"
to = "taking"
when = "result == 'start anyway'"
order = 1
[workflows.task.edges."a broken contract: stop"]
from = "a broken contract"
to = "stopped"
when = "result == 'stop'"
order = 2
'''
CHECKLIST = '''
import hashlib
import re

from vataga.plan.domain import Filed, Plan, Step


class Checklist:
    fields = {"boxes": "int"}

    def read(self, body, labels, size_labels):
        boxes = re.findall(r"^- \\[ \\] (.+)$", body, re.M)
        steps = tuple(Step(n, goal, (), ("tests/test_list.py::test_%d" % n,), None) for n, goal in enumerate(boxes, 1))
        return Filed(Plan(steps, hashlib.sha256(body.encode()).hexdigest()[:12]) if steps else None, {"boxes": len(boxes)})

    def without_plan(self, body):
        return re.sub(r"^- \\[ \\] .+\\n?", "", body, flags=re.M)
'''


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
        self.refusal, self.added, self.unmended = "", [], {}       # why the last settings were refused; the packages a step added; {task: its starts before it was mended}
        loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
        self.world, self.engine = build(folder, loaded=loaded)
        self.world.queued, self.world.blockers = [], {}
        self.engine.agent = self.agents = Agents(self.world)

    def task(self, number, blocked_by=()):
        self.world.states[number], self.world.blockers[number] = "open", list(blocked_by)
        self.world.queued.append(number)

    def sets(self, *texts):
        """The owner adds `texts` to the settings. Settings that do not load are refused, and the ones before stay, as in a core that serves."""
        file = self.folder / "engine.toml"
        before = file.read_text()
        file.write_text(before + "".join(texts))
        try:
            self.engine.loaded = settings.load(None, machine_file=self.folder / "machine.toml", shipped=shipped.DIR)
        except settings.SettingsError as error:
            self.refusal = str(error)
            file.write_text(before)

    def filing_contract(self):
        self.sets(FILING, FILING_CONTRACT)

    def names_parser(self, name):
        self.sets(FILING.replace("steps", name))

    def filing_rule(self, holds):
        self.sets(f'[repositories.{REPOSITORY}.task_filing.contract."one rule"]\nholds = "{holds}"\nsays = "it is missing"\n')

    def leaves_it_to_the_queue(self):
        self.sets(IN_THE_QUEUE)

    def writes_on_the_task(self):
        self.sets(ON_THE_TASK)

    def asks_about_filing(self):
        self.sets(ASKED)

    def one_at_a_time(self):
        self.sets("[queue]\nparallel = 1\n")

    def files(self, number, steps, tested=True, sizes=()):
        """A task as somebody files it: a plan of `steps` steps, each with a test, or the last one without, and size labels."""
        self.written(number, steps, tested, sizes)
        self.steps_pass()
        self.task(number)

    def written(self, number, steps, tested=True, sizes=()):
        """The text and the labels of the task are these from now on."""
        lines = [f"{n}. Goal {n}\n" + (f"   Green: tests/test_{n}.py::test_{n}\n" if tested or n < steps else "") for n in range(1, steps + 1)]
        self.world.task_bodies[number] = "The list is wrong.\n" + ("\n## Steps\n" + "".join(lines) if steps else "")
        self.world.task_labels[number] = tuple(f"size/{size}" for size in sizes)

    def mends(self, number, steps, size):
        self.unmended[number] = self.runs("worker", number)
        self.written(number, steps, True, [size])

    def started_unmended(self, number):
        """How often the worker was started for the task before it was mended."""
        return self.unmended[number]

    def refused(self):
        """Why the last settings were refused, or nothing."""
        return self.refusal

    def steps_pass(self):
        """The tests of a step pass whenever the engine runs them."""
        self.world.command_run = lambda folder, command: (0, "".join(f"PASSED {test}\n" for test in command.removeprefix(RERUN).split()) if command.startswith(RERUN) else "")

    def checkboxes(self, number, count):
        self.steps_pass()
        self.world.task_bodies[number] = "The list is wrong.\n" + "".join(f"- [ ] Box {n}\n" for n in range(1, count + 1))
        self.task(number)

    def comments_on(self, number):
        """The texts of the comments written on the task."""
        return [text for one, text in self.world.comments if one == number]

    def adds_parser(self, name):
        """A package beside vataga, as an install leaves it, that registers a parser."""
        folder = self.folder / "packages"
        info = folder / f"{name}-1.0.dist-info"
        info.mkdir(parents=True)
        (folder / f"{name}_parser.py").write_text(CHECKLIST)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (info / "entry_points.txt").write_text(f"[vataga.plan.parsers]\n{name} = {name}_parser:Checklist\n")
        sys.path.insert(0, str(folder))
        self.added.append((str(folder), f"{name}_parser"))

    def close(self):
        for folder, module in self.added:
            sys.path.remove(folder)
            sys.modules.pop(module, None)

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
            "cause": "cart.py:3 divides by the count", "reproduction": "the test fails", "reason": "an empty basket is valid",
            "tasks": [{"title": "An empty basket costs nothing", "body": "The total of an empty basket fails.", "size": "s",
                       **({"test": {"path": BUG_TEST, "text": BUG_TEXT}} if with_test else {})}]})
        self.agents.verdicts[("worker", 1)] = ("done", {"noticed": [
            {"location": "cart.py:3", "seen": "the total of an empty basket fails", "why": "an empty basket is valid"}]})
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
        self.world.rules_head = {"cart.py": "mended\n", **{"keeps": {BUG_TEST: BUG_TEXT}, "leaves out": {},
                                                         "changes": {BUG_TEST: BUG_TEXT.replace("== 0", "is not None")}}[does]}

    def example_task(self, number, does):
        """A task with an example that is not built yet; its worker `turns` it on or `leaves` it off."""
        off = f"Feature: The basket\n\n  @target @task-{self.world.parents.get(number, number)}\n  Scenario: An empty basket costs nothing\n    Given an empty basket\n"
        self.task(number)
        self.world.rules_base = {EXAMPLE: off}
        self.world.rules_head = {"cart.py": "changed\n", EXAMPLE: off if does == "leaves" else off.replace("@target ", "")}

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

    def goals_given(self, role, subject):
        """The goal of the one step each start of the role was given; a start that was given the whole task has none."""
        return [goal for told in self.told(role, subject) for goal in re.findall(r"^Goal: (.+)$", told, re.M)]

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
