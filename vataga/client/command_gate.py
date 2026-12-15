"""PreToolUse hook for Bash: `vataga hook command-gate <rule>...`, the hook's JSON on stdin.

A refusal exits 2 with the reason on stderr, which the agent sees. Rules judge the commands
shell_command.py finds, so quoted text, heredoc bodies and arguments of other commands never trigger them.
A command that cannot be parsed is refused.

    git-add  stage explicit paths only: no -A/--all, -f/--force or whole-tree pathspecs
    wait     no waiting on a timer (sleep, usleep, watch, read -t), no empty command run to pass time,
             no third identical command in a row whose output did not change
    test-run no whole-suite test run, judged by data: the JSON file named by $VATAGA_HOOK_DATA,
             {"test_runs": {<name>: {program, value_options, forms, bare, paths, pass_options, refuse_options,
             need_options, instead}}}. Without the variable nothing is refused; with an unusable file every
             command is. The folder judged is tool_input.workdir, else cwd, moved by `cd`. Known limit: for a
             hermes run after a standalone `cd`, `paths` judges from the process folder (the payload does not
             carry the session's folder); option rules and `bare` do not depend on it. `forms` match exact
             positional words, so a test directory (`vitest run src/actions`) is not judged by them.

A broken hook (unknown or no rule, bad data, any exception) exits 2: any other exit does not block.
"""

import json
import os
import re
import sys
from pathlib import Path

from .shell_command import PYTHON, PYTHON_VALUE_OPTIONS, UNDER_XARGS, Refused, walk_text

RUN_UNTIL = "`vataga run-until`"

GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
BROAD_PATHS = {".", "./", ":/", ":/.", ":(top)", "*"}
BROAD_LONG_FLAGS = {"--all", "--force"}
BROAD_SHORT_FLAGS = set("Af")


def broad_add(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_OPTIONS_WITH_VALUE else 1
    if args[i:i + 1] != ["add"]:
        return None
    paths_only = False
    for arg in args[i + 1:]:
        if not paths_only and arg == "--":
            paths_only = True
        elif not paths_only and arg.startswith("--"):
            if arg.split("=", 1)[0] in BROAD_LONG_FLAGS:
                return f"`{arg}`"
        elif not paths_only and arg.startswith("-") and len(arg) > 1:
            if BROAD_SHORT_FLAGS & set(arg[1:]):
                return f"`{arg}`"
        elif arg in BROAD_PATHS:
            return f"pathspec `{arg}`"
    return None


def git_add(name, args, env):
    found = broad_add(args) if name == "git" else None
    if found:
        raise Refused(f"Blocked {found}: stage explicit task paths only, without -A/--all, -f/--force or "
                      "whole-tree pathspecs; agent files ignored by Git are never staged.")


WAITERS = {"sleep", "usleep", "watch"}


def waiting(name, args, env):
    if name in WAITERS or name == "read" and any(re.match(r"-\w*t", arg) for arg in args):
        raise Refused(f"Do not wait on a timer. Run a long action until its outcome with {RUN_UNTIL} "
                      "(--ok/--fail patterns, --silence, --deadline), or in the background until its completion "
                      f"notice; to wait for a log line: {RUN_UNTIL} --ok <RE> -- tail -F <log>.")


IDLE = re.compile(r"(?:true|:|echo(?:\s+[^\w\s]{1,3})?)")
REPEATS = 2
TRANSCRIPT_TAIL = 262144


def own_transcript(payload):
    """A subagent's calls are in its own file next to the main transcript."""
    transcript, agent = payload.get("transcript_path"), payload.get("agent_id")
    if isinstance(transcript, str) and isinstance(agent, str) and re.fullmatch(r"[\w-]+", agent):
        candidate = os.path.join(transcript[:-len(".jsonl")] if transcript.endswith(".jsonl") else transcript,
                                 "subagents", "agent-%s.jsonl" % agent)
        if os.path.isfile(candidate):
            return candidate
    return transcript


def recent_bash(transcript):
    try:
        with open(transcript, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - TRANSCRIPT_TAIL))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return []
    calls, outputs = [], {}
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        content = (record.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Bash":
                calls.append((block.get("id"), (block.get("input") or {}).get("command") or ""))
            elif block.get("type") == "tool_result":
                outputs[block.get("tool_use_id")] = json.dumps(block.get("content"), ensure_ascii=False)
    return [(command, outputs.get(tool_id)) for tool_id, command in calls if tool_id in outputs]


def idle(command, payload):
    if IDLE.fullmatch(command.strip()):
        raise Refused("An empty command run to pass time: end the turn instead; a background command, a message or "
                      f"a notification wakes the session. To wait for a state, use {RUN_UNTIL}.")
    last = recent_bash(own_transcript(payload))[-REPEATS:]
    if len(last) == REPEATS and all(previous == command for previous, _ in last) and len({out for _, out in last}) == 1:
        raise Refused(f"The same command for the {REPEATS + 1}rd time in a row with unchanged output learns nothing: "
                      f"end the turn, or wait for the state with {RUN_UNTIL}.")


DATA_VAR = "VATAGA_HOOK_DATA"
CWD = "cwd:"  # like UNDER_XARGS, not a shell variable name
ENTRY_LISTS = ("value_options", "forms", "paths", "pass_options", "refuse_options", "need_options")
ENTRY_KEYS = {"program", "bare", "instead", *ENTRY_LISTS}
MIN_PREFIX = 3


def entry_problems(name, entry):
    """What is wrong with one `test_runs` entry; empty when it can be used."""
    if not isinstance(entry, dict):
        return [f"entry {name}: not a table"]
    problems = [f"entry {name}: unknown key {key}" for key in entry if key not in ENTRY_KEYS]
    program = entry.get("program")
    if not isinstance(program, str) or not program:
        problems.append(f"entry {name}: program must be a non-empty string")
    for key in ENTRY_LISTS:
        value = entry.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            problems.append(f"entry {name}: {key} must be a list of non-empty strings")
    if not isinstance(entry.get("bare", False), bool):
        problems.append(f"entry {name}: bare must be a boolean")
    if not isinstance(entry.get("instead", ""), str):
        problems.append(f"entry {name}: instead must be a string")
    return problems


def load_entries(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        raise Refused(f"Blocked: the test-run data {path} cannot be used: {error}")
    runs = data.get("test_runs") if isinstance(data, dict) else None
    if not isinstance(runs, dict):
        raise Refused(f"Blocked: the test-run data {path} cannot be used: not an object with a test_runs table")
    problems = [problem for name, entry in runs.items() for problem in entry_problems(name, entry)]
    if problems:
        raise Refused(f"Blocked: the test-run data {path} cannot be used: {'; '.join(problems)}")
    return list(runs.values())


def python_program(args):
    """The module or script a python command line runs, and that program's arguments."""
    i = 0
    while i < len(args) and args[i].startswith("-") and not args[i].startswith(("-m", "-c")):
        i += 2 if args[i] in PYTHON_VALUE_OPTIONS else 1
    if i >= len(args) or args[i].startswith("-c"):
        return None, []
    if args[i] == "-m":
        i += 1
    program = args[i].removeprefix("-m") if i < len(args) else ""
    return os.path.basename(program), args[i + 1:]


def repository_root(folder):
    return next((path for path in (folder, *folder.parents) if (path / ".git").exists()), None)


def expand_program(name, env):
    match = re.fullmatch(r"\$(?:(\w+)|\{(\w+)\})", name)
    if not match:
        return name
    key = match.group(1) or match.group(2)
    return os.path.basename(env.get(key) or os.environ.get(key) or name)


def resolve_option(word, entry):
    """The listed option `word` stands for, or None: equal, `--opt=value`, or an unambiguous start of a long one."""
    listed = {option for key in ("value_options", "pass_options", "refuse_options", "need_options")
              for option in entry.get(key, [])}
    key = word.split("=", 1)[0]
    if key in listed:
        return key
    if key.startswith("--") and len(key) >= MIN_PREFIX:
        matches = [option for option in listed if option.startswith("--") and option.startswith(key)]
        if len(matches) == 1:
            return matches[0]
    return None


def split_args(args, entry):
    """The listed options present and the positional words of a command line."""
    options, positionals, i = [], [], 0
    values = set(entry.get("value_options", []))
    while i < len(args):
        word = args[i]
        if word.startswith("-"):
            option = resolve_option(word, entry)
            if option:
                options.append(option)
                if option in values and "=" not in word:
                    i += 1
        elif not word.isdigit():  # digits: the descriptor of `2>&1`
            positionals.append(word)
        i += 1
    return options, positionals


def form_matches(form, positionals):
    words = form.split()
    return len(words) == len(positionals) and all(w in ("*", p) for w, p in zip(words, positionals))


def judge(entry, args, env):
    program = entry["program"]
    instead = entry.get("instead") or "the tests of what you changed"
    options, positionals = split_args(args, entry)

    def refuse(reason):
        raise Refused(f"Blocked {program} {reason}: run instead {instead}.")

    if set(options) & set(entry.get("pass_options", [])):
        return
    found = [option for option in entry.get("refuse_options", []) if option in options]
    if found:
        refuse(f"with {', '.join(found)}")
    need = entry.get("need_options", [])
    if need and not set(need) & set(options):
        refuse(f"without {', '.join(need)}")
    xargs = UNDER_XARGS in env
    if not xargs:
        if entry.get("bare") and not positionals:
            refuse("over the whole suite")
        if any(form_matches(form, positionals) for form in entry.get("forms", [])):
            refuse("over the whole suite")
    paths = entry.get("paths", [])
    folder = Path(env[CWD]).resolve()
    root = repository_root(folder) if paths else None
    if root is None or (xargs and not positionals):
        return
    whole = {(root / path).resolve() for path in paths}
    if any((folder / target.split("::")[0]).resolve() in whole for target in positionals or ["."]):
        refuse("over the whole suite")


def test_run(entries):
    def check(name, args, env):
        if PYTHON.match(name):
            name, args = python_program(args)
        if name is None:
            return
        name = expand_program(name, env)
        for entry in entries:
            if entry["program"] == name:
                judge(entry, args, env)
    return check


RULES = {"git-add": git_add, "wait": waiting, "test-run": None}
WHOLE_RULES = {"wait": idle}


def rule_problems(args):
    unknown = [rule for rule in args if rule not in RULES]
    if not args or unknown:
        return [f"command_gate: rules are {', '.join(RULES)}; got {' '.join(args) or 'none'}"]
    return []


def command_folder(payload):
    base = payload.get("cwd") or os.getcwd()
    workdir = (payload.get("tool_input") or {}).get("workdir")
    if isinstance(workdir, str) and workdir:
        return os.path.join(base, workdir)
    return base


def run(rules):
    try:
        payload = json.load(sys.stdin)
        command = payload.get("tool_input", {}).get("command") or ""
    except (ValueError, AttributeError):
        return 0

    checks = {"git-add": git_add, "wait": waiting}
    if "test-run" in rules:
        path = os.environ.get(DATA_VAR)
        checks["test-run"] = test_run(load_entries(path) if path else [])
    folder = command_folder(payload)

    def visit(name, args, env):
        nonlocal folder
        if name == "cd":
            path = next((arg for arg in args if not arg.startswith("-")), "~")
            folder = os.path.join(folder, os.path.expanduser(path))
        for rule in rules:
            checks[rule](name, args, {**env, CWD: folder})

    for rule in rules:
        if rule in WHOLE_RULES:
            WHOLE_RULES[rule](command, payload)
    walk_text(command, {}, visit)
    return 0


def main(rules):
    problems = rule_problems(rules)
    if problems:
        print("; ".join(problems), file=sys.stderr)
        return 2
    try:
        return run(rules)
    except Refused as refusal:
        print(refusal, file=sys.stderr)
        return 2
    except Exception as error:
        print(f"command_gate: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
