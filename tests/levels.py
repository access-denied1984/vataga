"""A pytest plugin: every test has a level, and a test that reaches outside of its level fails at once.

The rules are `product/architecture/test-levels.feature`. Usable alone: `-p tests.levels`.

The border is watched by an audit hook. Who reached is told by the scope the running thread belongs to: the test (with its fixtures),
or the setup of a fixture several tests share, or nobody.
"""
import _thread
import functools
import os
import sys
import threading
import time

import pytest
from _pytest.fixtures import FixtureDef, FixtureRequest

LIST = "product/architecture/not-unit-yet.txt"
NAMED = ("git", "process", "network")
LEVELS = ("unit", "integration", "contract", "live")
# what an integration test of the thing may use; each may wait
MAY_USE = {"git": {"git", "sleep"}, "network": {"network", "sleep"}, "process": {"process", "git", "network", "sleep"}}
PROCESS_EVENTS = {"os.fork", "os.forkpty", "os.system"}
PROGRAM_EVENTS = {"subprocess.Popen", "os.posix_spawn", "os.exec"}
NETWORK_EVENTS = {"socket.connect", "socket.bind", "socket.getaddrinfo"}
ADVICE = {
    "unit": "A unit test holds one rule by a call of its function: do that, or mark the test "
            '@pytest.mark.integration("git", "process" or "network"), the one real thing it needs. It may not sleep either: '
            "wait in an integration test, or set the time.",
    "integration": "An integration test names one real thing, and `process` may use the other two: keep to the thing, or name the other.",
}
BAD_WORD = f"integration(<thing>) takes one of: {', '.join(NAMED)}"

local = threading.local()      # `.scope`: whose the running thread is; a thread is never told by its id, ids are used again
test_key = pytest.StashKey()


class LevelError(BaseException):
    """No `Exception`: the code under test does not take it for a failure of its own."""


class Test:
    """One test and what counts as it: its fixtures, its threads."""
    def __init__(self, nodeid, level, may_use):
        self.nodeid, self.level, self.may_use = nodeid, level, may_use     # `may_use` None: held to nothing
        self.live = True
        self.reached = []      # what it may not use and did
        self.shared = set()    # the `Setup` of each shared fixture it used
        self.told = set()

    def words(self, thing):
        article = "an" if self.level == "integration" else "a"
        return f"{self.nodeid}: {article} {self.level} test may not use: {thing}"

    def refused(self, thing):
        return self.may_use is not None and thing not in self.may_use


class Setup:
    """What one setup of a fixture of a wider scope reached for: it counts for each test that uses the fixture."""
    def __init__(self):
        self.reached = []
        self.shared = set()


NOBODY = object()      # the taking down of a shared fixture, and what its threads do


def every_need(shared):
    seen, found, left = set(), [], list(shared)
    while left:
        setup = left.pop()
        if setup not in seen:
            seen.add(setup)
            found += setup.reached
            left += setup.shared
    return found


def thing_of(event, args):
    """What an audit event reaches for outside, None for any other event."""
    if event in PROGRAM_EVENTS:
        name = os.path.basename(os.fsdecode(args[0]))
        return "git" if name == "git" else "process"
    if event in NETWORK_EVENTS:
        return "network"
    if event in PROCESS_EVENTS:
        return "process"
    if event == "time.sleep" and args[0] > 0:
        return "sleep"
    return None


def watch(event, args):
    scope = getattr(local, "scope", None)
    if scope is None or scope is NOBODY:
        return
    thing = thing_of(event, args)
    if thing is None:
        return
    if isinstance(scope, Setup):
        scope.reached.append(thing)
    elif scope.live and scope.refused(thing):
        scope.reached.append(thing)
        raise LevelError(f"{scope.words(thing)}. {ADVICE[scope.level]}")


def handed_on(function):
    """`function` as the body of a new thread: the thread belongs to whom its starter does."""
    scope = getattr(local, "scope", None)
    if isinstance(scope, Setup):
        scope = NOBODY

    def body(*args, **kwargs):
        local.scope = scope
        return function(*args, **kwargs)
    return body


def starting(start):
    @functools.wraps(start)
    def with_scope(function, *args, **kwargs):
        return start(handed_on(function), *args, **kwargs)
    return with_scope


def watch_threads():
    for name in ("start_new_thread", "start_new", "start_joinable_thread"):
        if hasattr(_thread, name):
            setattr(_thread, name, starting(getattr(_thread, name)))
    for name in ("_start_new_thread", "_start_joinable_thread"):      # `threading` holds its own names of them
        if hasattr(threading, name):
            setattr(threading, name, starting(getattr(threading, name)))


def tell_of_sleep():
    """Python tells the audit hooks of `time.sleep` from 3.13 on."""
    if sys.version_info < (3, 13):
        real = time.sleep

        @functools.wraps(real)
        def sleep(seconds):
            sys.audit("time.sleep", seconds)
            real(seconds)
        time.sleep = sleep


def note_use(fixturedef):
    """The running test, or the setup of a shared fixture, uses the fixture."""
    scope, setup = getattr(local, "scope", None), getattr(fixturedef, "_level_setup", None)
    if setup is not None and isinstance(scope, (Test, Setup)):
        scope.shared.add(setup)


def watch_fixtures():
    """Every use of a fixture passes through one of these two: `execute` also when the setup fails or its value is cached from an
    earlier test, `_get_active_fixturedef` also when this test holds it already (a shared fixture may ask for it while it is set up)."""
    execute, active = FixtureDef.execute, FixtureRequest._get_active_fixturedef

    def executed(self, request):
        try:
            return execute(self, request)
        finally:
            note_use(self)

    def asked(self, argname):
        fixturedef = active(self, argname)
        note_use(fixturedef)
        return fixturedef
    FixtureDef.execute, FixtureRequest._get_active_fixturedef = executed, asked


sys.addaudithook(watch)
watch_threads()
tell_of_sleep()
watch_fixtures()


def pytest_addoption(parser):
    parser.addoption("--level", choices=LEVELS, help="run the tests of one level alone")


def pytest_configure(config):
    config.addinivalue_line("markers", "unit: a unit test (the default): it reaches nothing outside")
    config.addinivalue_line("markers", "integration(thing): a test with one real thing: git, process or network")
    listed = config.rootpath / LIST
    config._level_listed = set(listed.read_text("utf-8").split()) if listed.is_file() else set()


def level_of(nodeid, marker, listed):
    """The level of a test: `marker` gives its closest mark of a name, `listed` is the list of the tests older than the levels."""
    for folder in ("contract", "live"):
        if nodeid.startswith(f"tests/{folder}/"):
            return folder
    if marker("unit"):
        return "unit"
    if marker("integration") or marker("feature_example") or nodeid.startswith("tests/bugs/") or nodeid.split("[")[0] in listed:
        return "integration"
    return "unit"


def item_level(item):
    return level_of(item.nodeid, item.get_closest_marker, item.config._level_listed)


@pytest.hookimpl(trylast=True)      # after the marks a conftest adds to what it collected
def pytest_collection_modifyitems(config, items):
    wanted = config.getoption("level")
    if not wanted:
        return
    kept, others = [], []
    for item in items:
        (kept if item_level(item) == wanted else others).append(item)
    items[:] = kept
    config.hook.pytest_deselected(items=others)


def test_of(item):
    level = item_level(item)
    may_use = set() if level == "unit" else None
    mark = item.get_closest_marker("integration")
    if level == "integration" and mark and names_a_thing(mark):
        may_use = MAY_USE[mark.args[0]]
    return Test(item.nodeid, level, may_use)


def names_a_thing(mark):
    return len(mark.args) == 1 and not mark.kwargs and mark.args[0] in NAMED


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    test = item.stash[test_key] = test_of(item)
    before, local.scope = getattr(local, "scope", None), test
    try:
        return (yield)
    finally:
        test.live = False
        local.scope = before


def refusal(nodeid, marker):
    """The words for a mark `integration` that names no thing, whatever the level of the test is; None for any other."""
    mark = marker("integration")
    return f"{nodeid}: {BAD_WORD}" if mark and not names_a_thing(mark) else None


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    words = refusal(item.nodeid, item.get_closest_marker)
    if words:
        pytest.fail(words, pytrace=False)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef, request):
    if request.scope == "function":      # it counts as the test
        return (yield)
    user, setup = getattr(local, "scope", None), Setup()
    fixturedef._level_setup = setup
    held = []

    def taken_down():           # finalizers run last first: this one after the fixture's own
        local.scope = held.pop()

    def taking_down():          # and this one before them
        held.append(getattr(local, "scope", None))
        local.scope = NOBODY

    fixturedef.addfinalizer(taken_down)
    local.scope = setup
    try:
        return (yield)
    finally:
        local.scope = user
        fixturedef.addfinalizer(taking_down)


def settle(report, test, refused):
    """The report fails for what the test reached, its code having caught the error or not, and for a `refused` mark, however the
    test ended: a fixture may have skipped it, or it was expected to fail."""
    reached = list(test.reached)
    # what shared fixtures needed is told once their setup is over: with the call, or with a setup that did not get there
    if report.when != "setup" or not report.passed:
        reached += [thing for thing in every_need(test.shared) if test.refused(thing)]
    new = [thing for thing in dict.fromkeys(reached) if thing not in test.told]
    words = []
    if refused and (report.when == "call" or (report.when == "setup" and not report.passed)):
        words.append(refused)
    if new:
        test.told.update(new)
        words += [test.words(thing) for thing in new] + [ADVICE[test.level]]
    if words:
        before = f"\n\n{report.longreprtext}" if report.failed and report.longreprtext != refused else ""
        report.outcome, report.longrepr = "failed", "\n".join(words) + before
        vars(report).pop("wasxfail", None)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    report = yield
    test = item.stash.get(test_key, None)
    if test is not None:
        settle(report, test, refusal(item.nodeid, item.get_closest_marker))
    return report
