"""The rules a task may not change: which paths are the rules, how a `.feature` file is read into examples, and the problems
a head makes by changing them or by leaving its own examples off. Pure: the git reads and the tracker reads are `run.run_rules`'s.

A task's head may only turn an example on: take the target tag out of the tags of an example that carries a tag of the task (or of the task
it is a part of). Everything else in the files of the rules is a problem.
"""
from dataclasses import dataclass
from fnmatch import fnmatchcase

FEATURE, RULE, BACKGROUND = "feature", "rule", "background"
GLOB = "*?["
EXAMPLE_KEYWORDS = ("Scenario:", "Example:")
OUTLINE_KEYWORDS = ("Scenario Outline:", "Scenario Template:")
BLOCK_KEYWORDS = ("Examples:", "Scenarios:")
STEP_WORDS = ("Given ", "When ", "Then ", "And ", "But ", "* ")


@dataclass(frozen=True)
class Example:
    key: tuple[str, ...]     # (Feature title, Rule title or "", scenario title, Examples block index as text or "")
    line: int                # the line of its scenario keyword (of its `Examples:` for a block)
    tags: frozenset[str]     # its tags with those of its Feature, Rule, scenario and Examples block
    body: tuple[str, ...]    # its steps, description and table rows, stripped


@dataclass(frozen=True)
class Frame:                 # what is no example but is a rule all the same
    key: tuple[str, ...]     # ("feature", title) | ("rule", Feature title, Rule title) | ("background", Feature title, Rule title or "")
    line: int
    tags: frozenset[str]     # its own tags (a Feature's or a Rule's; a Background has none)
    body: tuple[str, ...]    # its description (and a text-only Rule's text) or the Background's steps, stripped


class Unparsed(Exception):
    """A `.feature` the parser refuses, or two items with one key."""


def under(path, paths):
    """`path` is one of `paths`, is under a folder of them (an entry ending in `/`), or matches a glob of them (`fnmatchcase`: `*` crosses `/`)."""
    for entry in paths:
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
        elif any(mark in entry for mark in GLOB):
            if fnmatchcase(path, entry):
                return True
        elif path == entry:
            return True
    return False


def own_tags(task_tag, numbers):
    """The tags that name the tasks `numbers`: `task_tag` with `{number}` filled in."""
    return {task_tag.replace("{number}", str(number)) for number in numbers}


def tags_of(line):
    """The tags of a tag line (a `#` starts a comment)."""
    found = []
    for word in line.split():
        if word.startswith("#"):
            break
        if not word.startswith("@") or len(word) < 2:
            raise Unparsed(f"a tag line holds {word!r}")
        found.append(word)
    return found


def keyword_of(line, words):
    return next((word for word in words if line.startswith(word)), None)


class Reader:
    """One pass over the lines of a `.feature`: the items it finds, each under its key."""

    def __init__(self):
        self.examples: dict = {}
        self.frames: dict = {}
        self.placements: dict = {}       # an example key: the tags of its Feature, Rule, scenario and `Examples:` lines, kept apart
        self.feature = self.rule = ""
        self.feature_tags: frozenset = frozenset()
        self.rule_tags: frozenset = frozenset()
        self.item = None            # the item that collects the text lines now: a dict with `body`
        self.scenario = None        # the scenario or outline being read: a dict

    def once(self, store, key, item):
        if key in store:
            raise Unparsed(f"line {item.line if hasattr(item, 'line') else item['line']}: {' / '.join(part for part in key if part)} is there twice")
        store[key] = item

    def frame(self, key, line, tags):
        self.item = {"line": line, "tags": frozenset(tags), "body": [], **({"starts": False} if key[0] == BACKGROUND else {})}
        self.once(self.frames, key, self.item)

    def take(self, line, number):
        """A text line of the item being read: a description, a step, a table row or the start of a doc string. After the first step of a
        scenario or a background, and after the first row of an Examples block, only what belongs there is read."""
        item, row = self.item, line.startswith("|")
        if "rows" in item:          # an Examples block: a description, then its table
            if item["rows"] and not row:
                raise Unparsed(f"line {number}: {line!r} comes after the table")
            item["rows"] = row
        elif "starts" in item:      # a scenario or a background: a description, then steps with their tables and doc strings
            step = line.startswith(STEP_WORDS) or line == "*"
            if (row and not item["starts"]) or (item["starts"] and not (row or step or line.startswith(('"""', "```")))):
                raise Unparsed(f"line {number}: {line!r} is no step of this scenario")
            item["starts"] = item["starts"] or step
        item["body"].append(line)

    def close(self):
        """The scenario read so far is complete: an example is made of it (of an outline, one per Examples block)."""
        scenario, self.scenario, self.item = self.scenario, None, None
        if scenario is None:
            return
        inherited = self.feature_tags | self.rule_tags | frozenset(scenario["tags"])
        base = ("outline" if scenario["outline"] else "scenario", *scenario["body"])
        scopes = (("feature", self.feature_tags), ("rule", self.rule_tags), ("scenario", frozenset(scenario["tags"])),)
        if not scenario["blocks"]:
            key = (self.feature, self.rule, scenario["title"], "")
            self.once(self.examples, key, Example(key, scenario["line"], inherited, base))
            self.placements[key] = scopes
        for index, block in enumerate(scenario["blocks"]):
            key = (self.feature, self.rule, scenario["title"], str(index))
            self.once(self.examples, key, Example(key, block["line"], inherited | frozenset(block["tags"]), base + (f"Examples: {block['title']}", *block["body"])))
            self.placements[key] = scopes + (("examples", frozenset(block["tags"])),)


def parse(text):
    """`(examples, frames)` of a `.feature` text by key; `Unparsed` for a file the reader refuses or two items of one key."""
    return _parse(text)[:2]


def _parse(text):
    """`(examples, frames, placements)`; `placements` keeps the tags of a Feature, a Rule, a scenario and an `Examples:` block apart, so a tag moved between any of them is a change and not an equal union."""
    reader = Reader()
    tags: list[str] = []
    fence = ""          # the opening of the doc string being read
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if fence:
            reader.item["body"].append(raw)
            fence = "" if line.startswith(fence) else fence
            continue
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            try:
                tags += tags_of(line)
            except Unparsed as error:
                raise Unparsed(f"line {number}: {error}") from None
            continue
        if word := keyword_of(line, ("Feature:",)):
            if reader.feature:
                raise Unparsed(f"line {number}: a second Feature")
            reader.feature, reader.feature_tags = line[len(word):].strip(), frozenset(tags)
            reader.frame((FEATURE, reader.feature), number, tags)
        elif not reader.feature:
            raise Unparsed(f"line {number}: {line!r} comes before the Feature")
        elif word := keyword_of(line, ("Rule:",)):
            reader.close()
            reader.rule, reader.rule_tags = line[len(word):].strip(), frozenset(tags)
            reader.frame((RULE, reader.feature, reader.rule), number, tags)
        elif keyword_of(line, ("Background:",)):
            reader.close()
            reader.frame((BACKGROUND, reader.feature, reader.rule), number, ())
        elif word := keyword_of(line, (*EXAMPLE_KEYWORDS, *OUTLINE_KEYWORDS)):
            reader.close()
            reader.scenario = reader.item = {"title": line[len(word):].strip(), "line": number, "tags": list(tags), "body": [], "blocks": [], "starts": False, "outline": word in OUTLINE_KEYWORDS}
        elif word := keyword_of(line, BLOCK_KEYWORDS):
            if reader.scenario is None or not reader.scenario["outline"]:
                raise Unparsed(f"line {number}: Examples outside an outline")
            reader.item = {"title": line[len(word):].strip(), "line": number, "tags": list(tags), "body": [], "rows": False}
            reader.scenario["blocks"].append(reader.item)
        elif reader.item is None:
            raise Unparsed(f"line {number}: {line!r} is outside a Feature")
        else:
            reader.take(line, number)
            fence = line[:3] if line[:3] in ('"""', "```") and not (len(line) > 3 and line.endswith(line[:3])) else ""
        tags = []
    reader.close()
    if tags:
        raise Unparsed("tags at the end of the file name nothing")
    return reader.examples, {key: Frame(key, item["line"], item["tags"], tuple(item["body"])) for key, item in reader.frames.items()}, reader.placements


def title_of(key):
    return key[-1] if key[0] != BACKGROUND else (key[2] or key[1])


def problems(own, target_tag, before, after):
    """What the head changes in the files of the rules that a task may not (see the module); the paths are `{path: text or None}` at the fork
    and at the head, in path order."""
    found = []
    for path in sorted(set(before) | set(after)):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        if old is None:
            found.append(f"{path}: added")
        elif new is None:
            found.append(f"{path}: removed")
        elif not path.endswith(".feature"):
            found.append(f"{path}: changed")
        else:
            found += feature_problems(path, old, new, own, target_tag)
    return found


def still_off(own, target_tag, files):
    """The examples of the feature files `{path: text or None}` that carry a tag of `own` and the target tag, one problem each. A file the reader
    refuses names none: a head that broke it is told so by `problems`."""
    found = []
    for path, text in sorted(files.items()):
        if text is None:
            continue
        try:
            examples = parse(text)[0]
        except Unparsed:
            continue
        found += [f"{path}:{example.line}: this example of the task is still off"
                  for example in examples.values() if target_tag in example.tags and own & example.tags]
    return found


def feature_problems(path, old, new, own, target_tag):
    try:
        after_examples, after_frames, after_placements = _parse(new)
    except Unparsed as error:
        return [f"{path}: does not parse: {error}"]
    try:
        before_examples, before_frames, before_placements = _parse(old)
    except Unparsed:
        return [f"{path}: changed"]         # the fork's file is compared as text
    found = []
    old_frames, new_frames = before_frames, after_frames
    for key, frame in new_frames.items():
        was = old_frames.get(key)
        if was is None:
            found.append(f"{path}:{frame.line}: {key[0]} added")
            continue
        if was.body != frame.body:
            found.append(f"{path}:{frame.line}: {key[0]} changed")
        if (was.tags ^ frame.tags) - ({target_tag} - frame.tags):      # `target_tag` taken out is judged in the examples it turns on
            found.append(f"{path}:{frame.line}: {key[0]} tags changed")
    found += [f"{path}: {key[0]} removed: {title_of(key)}" for key in old_frames if key not in new_frames]
    old_examples, new_examples = before_examples, after_examples
    for key, example in new_examples.items():
        was = old_examples.get(key)
        if was is None:
            found.append(f"{path}:{example.line}: example added")
            continue
        if was.body != example.body:
            found.append(f"{path}:{example.line}: example changed")
        added, taken = example.tags - was.tags, was.tags - example.tags
        gained = [new - old for (_, old), (_, new) in zip(before_placements[key], after_placements[key])]
        lost = [old - new for (_, old), (_, new) in zip(before_placements[key], after_placements[key])]
        moved = bool(set().union(*gained) & set().union(*lost))     # a tag in one line after and another before moved between them
        if target_tag in added:
            found.append(f"{path}:{example.line}: turns off an example")
        if (added - {target_tag}) or (taken - {target_tag}) or moved:
            found.append(f"{path}:{example.line}: tags changed")
        if target_tag in taken and not own & was.tags:
            found.append(f"{path}:{example.line}: turns on an example of another task")
    found += [f"{path}: example removed: {key[2]}" for key in old_examples if key not in new_examples]
    return found
