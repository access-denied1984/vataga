"""The boundary check of `docs/adr/0002-new-code-by-context.md`: import-linter contracts made from `product/contexts.md`.

The modules and the legacy paths are read from that file; one contract per rule and module, so a failure names the
module and the layer in the contract's name and the import it found.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

LAYERS = ("domain", "application", "adapters")
# a layer may not import these layers of its own module (depending inward); legacy code is added for domain and application
INWARD = {"domain": ("application", "adapters"), "application": ("adapters",)}
NO_LEGACY = ("domain", "application")
# Existing non-product code folders; their children are still checked individually.
SUPPORT_FOLDERS = {
    "tests", "tests.agents", "tests.agents.fixtures", "tests.client", "tests.engine",
    "tests.engine.fixtures", "tests.fakes", "tests.live", "tests.product", "tests.product.steps",
    "scripts", "tools", "tools.coverage", "tools.coverage.python", "tools.test-affected-tests",
    "plugins", "plugins.vataga", "plugins.vataga.dashboard", "plugins.vataga.desktop", "plugins.vataga.tests",
    "examples", "examples.adapters", "examples.adapters.file-tracker", "examples.adapters.github-reader",
    "stories", "stories.mocks", "tests.fixtures", "tests.fixtures.stand",
    "plugins.vataga.tests.data", "plugins.vataga.tests.data.hermes_recorder",
}
CODE_EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".sh", ".go", ".rs", ".java", ".c", ".h", ".cpp", ".hpp", ".rb", ".php", ".swift", ".kt", ".cs"}
RUN = "import sys; from importlinter.cli import lint_imports_command as run; sys.exit(run())"


def dotted(path):
    """`vataga/plan` -> `vataga.plan`; `vataga/cli.py` -> `vataga.cli`; `vataga/__init__.py` -> `vataga`."""
    name = path.removesuffix(".py").strip("/").replace("/", ".")
    return name.removesuffix(".__init__")      # `vataga/__init__.py` is the package `vataga`


def read_contexts(text):
    """(modules, legacy) as dotted names: the Module column of the table and the bullets under `## Legacy`."""
    modules, legacy, in_legacy = [], [], False
    for line in text.splitlines():
        if line.startswith("#"):
            in_legacy = line.strip().lower() == "## legacy"
        elif in_legacy:
            found = re.match(r"-\s+`([^`]+)`", line)
            legacy += [dotted(found[1])] if found else []
        elif line.startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and re.fullmatch(r"`[^`]+`", cells[2]):
                modules.append(dotted(cells[2].strip("`")))
    return modules, legacy


def exists(root, name):
    base = Path(root, *name.split("."))
    return base.is_dir() or base.with_suffix(".py").is_file()


def contracts(root, modules, legacy):
    """(name, source, forbidden) for each rule whose modules exist under `root`; a missing one has nothing to check."""
    rules = []
    legacy = [name for name in legacy if exists(root, name)]
    ancestors = [name for name in legacy if any(m.startswith(name + ".") for m in modules)]
    legacy = [name for name in legacy if name not in ancestors]
    for module in (m for m in modules if exists(root, m)):
        short = module.rsplit(".", 1)[-1]
        layers = {layer: f"{module}.{layer}" for layer in LAYERS if exists(root, f"{module}.{layer}")}
        for layer, own in layers.items():
            for target in INWARD.get(layer, ()):
                if target in layers:
                    rules.append((f"the {layer} layer of {short} does not import its {target} layer", own, [layers[target]]))
            if layer in NO_LEGACY and ancestors:
                rules.append((f"the {layer} layer of {short} does not import legacy code", own, ancestors, False))
                rules.append((f"the {layer} layer of {short} does not import legacy code", own + ".**", ancestors, False))
            if layer in NO_LEGACY and legacy:
                rules.append((f"the {layer} layer of {short} does not import legacy code", own, legacy))
        for other in (m for m in modules if m != module and exists(root, m)):
            hidden = [f"{other}.{layer}" for layer in ("domain", "adapters") if exists(root, f"{other}.{layer}")]
            if hidden:
                name = f"{short} uses {other.rsplit('.', 1)[-1]} only through its application layer"
                rules.append((name, module, hidden))
    return rules


def config(rules, package):
    lines = ["[importlinter]", f"root_package = {package}", ""]
    for number, rule in enumerate(rules):
        name, source, forbidden = rule[:3]
        lines += [f"[importlinter:contract:{number}]", f"name = {name}", "type = forbidden", f"source_modules = {source}",
                  "forbidden_modules =", *[f"    {item}" for item in forbidden],
                  "allow_indirect_imports = true", *(["as_packages = false"] if len(rule) == 4 else []), ""]     # only the direct import counts, a path through legacy code does not
    return "\n".join(lines)


def check(root, contexts, workdir):
    """Check product code folders and import contracts under `root`; return (passed, output)."""
    contexts_text = Path(contexts).read_text("utf-8")
    modules, legacy = read_contexts(contexts_text)
    legacy_section = re.search(r"(?im)^## legacy\s*$([\s\S]*?)(?=^#|\Z)", contexts_text)
    legacy_paths = re.findall(r"(?m)^-\s+`([^`]+)`", legacy_section[1]) if legacy_section else []
    legacy_folders = {dotted(path) for path in legacy_paths if not path.endswith('.py')}
    package = (modules or legacy)[0].split(".")[0]
    listed = set(modules + legacy)
    unlisted = []
    def scan(parent, prefix):
        for folder in sorted(parent.iterdir()):
            if not folder.is_dir() or folder.name.startswith(".") or folder.name == "__pycache__":
                continue
            name = f"{prefix}.{folder.name}" if prefix else folder.name
            if name in modules or name in legacy_folders:
                continue
            if name in SUPPORT_FOLDERS or any(item.startswith(name + ".") for item in listed):
                scan(folder, name)
            elif any(path.is_file() and path.suffix.lower() in CODE_EXTENSIONS
                     and not any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(folder).parts)
                     for path in folder.rglob("*")):
                unlisted.append(folder.relative_to(root).as_posix())

    scan(Path(root), "")
    if unlisted:
        return False, "Unlisted code folders: " + ", ".join(unlisted)
    rules = contracts(root, modules, legacy)
    if not rules:
        return True, "no contract to check"
    ini = Path(workdir) / "boundaries.ini"
    ini.write_text(config(rules, package), "utf-8")
    done = subprocess.run([sys.executable, "-c", RUN, str(ini), "--no-cache", "--no-logo"],
                          cwd=root, env={**os.environ, "PYTHONPATH": str(root)}, capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr
