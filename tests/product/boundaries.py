"""The boundary check of `docs/adr/0001-a-module-per-context.md`: import-linter contracts made from `product/contexts.md`.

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
RUN = "import sys; from importlinter.cli import lint_imports_command as run; sys.exit(run())"


def dotted(path):
    """`vataga/plan` -> `vataga.plan`; `vataga/cli.py` -> `vataga.cli`; `vataga/__init__.py` -> `vataga`."""
    name = path.removesuffix(".py").strip("/").replace("/", ".")
    return name.removesuffix(".__init__")      # `vataga/__init__.py` is the package `vataga`


def _entries(text):
    """(kind, path) for every module row, planned row and legacy bullet, in file order."""
    entries, in_legacy, in_planned = [], False, False
    for line in text.splitlines():
        if line.startswith("#"):
            in_legacy = line.strip().lower() == "## legacy"
            in_planned = line.strip().lower() == "## planned"
        elif in_legacy:
            found = re.match(r"-\s+`([^`]+)`", line)
            if found:
                entries.append(("legacy", found[1]))
        elif line.startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and re.fullmatch(r"`[^`]+`", cells[2]):
                entries.append(("planned" if in_planned else "module", cells[2].strip("`")))
    return entries


def read_contexts(text):
    """(modules, legacy) as dotted names: the Module column of the table and the bullets under `## Legacy`."""
    modules, legacy = [], []
    for kind, path in _entries(text):
        if kind != "planned":
            (modules if kind == "module" else legacy).append(dotted(path))
    return modules, legacy


def read_planned(text):
    """The dotted names of the modules under `## Planned`: they may be absent, and are checked once their folder exists."""
    return [dotted(path) for kind, path in _entries(text) if kind == "planned"]


def legacy_folders(text):
    """The dotted names of the legacy folders: a bullet that names a directory, not a `.py` file."""
    return {dotted(path) for kind, path in _entries(text) if kind == "legacy" and not path.endswith(".py")}


def exists(root, name):
    base = Path(root, *name.split("."))
    return base.is_dir() or base.with_suffix(".py").is_file()


def legacy_descendants(root, ancestor, modules):
    """The code beside the listed modules beneath a legacy ancestor: its children that are neither a module nor inside one.

    A child that holds a listed module is walked on; a child with no Python code is left out, it is not in the import graph.
    """
    found = []
    for child in sorted(Path(root, *ancestor.split(".")).iterdir()):
        name = f"{ancestor}.{child.name.removesuffix('.py')}"
        if child.name in ("__init__.py", "__pycache__") or name in modules:
            continue
        if child.is_dir() and any(m.startswith(name + ".") for m in modules):
            found += legacy_descendants(root, name, modules)
        elif child.is_dir() and any(child.rglob("*.py")) or child.is_file() and child.suffix == ".py":
            found.append(name)
    return found


def contracts(root, modules, legacy):
    """(name, source, forbidden) for each rule whose modules exist under `root`; a missing one has nothing to check."""
    rules = []
    legacy = [name for name in legacy if exists(root, name)]
    ancestors = [name for name in legacy if any(m.startswith(name + ".") for m in modules)]
    legacy = [name for name in legacy if name not in ancestors]
    descendants = [d for name in ancestors for d in legacy_descendants(root, name, modules)]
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
                if descendants:
                    rules.append((f"the {layer} layer of {short} does not import legacy code", own, descendants))
            if layer in NO_LEGACY and legacy:
                rules.append((f"the {layer} layer of {short} does not import legacy code", own, legacy))
        for other in (m for m in modules if m != module and exists(root, m)):
            hidden = [f"{other}.{layer}" for layer in ("domain", "adapters") if exists(root, f"{other}.{layer}")]
            if hidden:
                name = f"{short} uses {other.rsplit('.', 1)[-1]} only through its application layer"
                rules.append((name, module, hidden))
    return rules


def namespace_roots(root, modules):
    """The listed modules that sit below a namespace package (a folder without `__init__.py`) under the package.

    import-linter does not find a module below a namespace package from the root package alone: it reports the
    contract's source module missing. Such a module is named as a root package of its own.
    """
    found = []
    for module in modules:
        parts = module.split(".")
        if exists(root, module) and any(not Path(root, *parts[:depth], "__init__.py").is_file() for depth in range(2, len(parts))):
            found.append(module)
    return found


def config(rules, package, extra_roots=()):
    roots = f"root_package = {package}" if not extra_roots else "\n".join(["root_packages =", *[f"    {name}" for name in (package, *extra_roots)]])
    lines = ["[importlinter]", roots, ""]
    for number, rule in enumerate(rules):
        name, source, forbidden = rule[:3]
        lines += [f"[importlinter:contract:{number}]", f"name = {name}", "type = forbidden", f"source_modules = {source}",
                  "forbidden_modules =", *[f"    {item}" for item in forbidden],
                  "allow_indirect_imports = true", *(["as_packages = false"] if len(rule) == 4 else []), ""]     # only the direct import counts, a path through legacy code does not
    return "\n".join(lines)


# Files that are never source code: documentation, media, archives, binaries and data/config formats.
# Everything else counts as code, so a language added later fails the check instead of silently passing.
NON_CODE_EXTENSIONS = {
    ".md", ".markdown", ".mdx", ".rst", ".txt", ".adoc",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".bmp", ".tif", ".tiff", ".avif",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".tar",
    ".whl", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a", ".obj", ".class", ".jar", ".war",
    ".pyc", ".pyo", ".pyd", ".wasm", ".elc",
    ".json", ".jsonc", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".properties",
    ".csv", ".tsv", ".xml",
    ".lock", ".sum",
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
}

# Extensionless or dotfiles that are never source code.
NON_CODE_FILES = {
    "readme", "license", "licence", "copying", "notice", "authors", "contributors",
    "changelog", "changes", "codeowners", ".gitignore", ".gitattributes", ".editorconfig",
    ".dockerignore", ".ds_store", ".env", ".env.example", ".env.sample", ".env.template",
    ".npmrc", ".yarnrc", ".nvmrc", ".python-version", ".tool-versions",
}

# Files that are source even though a suffix looks like data.
CODE_FILENAMES = {"cmakelists.txt"}


def _is_code_file(path):
    """Whether one file is source code; a language not listed in the non-code set counts."""
    name = path.name.lower()
    if name in CODE_FILENAMES:
        return True
    if name in NON_CODE_FILES:
        return False
    return path.suffix.lower() not in NON_CODE_EXTENSIONS


def _has_code(folder):
    """Whether the folder holds source code, anywhere below it (except generated bytecode)."""
    return any(
        path.is_file()
        and "__pycache__" not in path.relative_to(folder).parts
        and _is_code_file(path)
        for path in folder.rglob("*")
    )


def _has_code_files(folder, prefix="", modules=()):
    """Whether the folder holds source code directly in it, not in its subfolders and not a listed module.

    A listed module directly in the folder is the folder's own module, not code the folder adds;
    a namespace package holding one is still a namespace.
    """
    for path in folder.iterdir():
        if not path.is_file() or not _is_code_file(path):
            continue
        name = path.name.removesuffix(".py") if path.suffix == ".py" else path.name
        if f"{prefix}.{name}" not in modules:
            return True
    return False


def scan_folders(root, package, modules, legacy_folders):
    """The code folders under the package that are neither a module nor a legacy folder.

    A folder that holds a listed module is a container: it is allowed only when it is a namespace,
    without `__init__.py` and without source code of its own; a regular package or one with its own
    code is unlisted. A module's three layer folders are its own code; a folder inside one of them
    is its own code only when it is a listed module, a listed legacy folder or a namespace container
    of one, otherwise it is unlisted. Everything under a listed legacy folder is legacy, but a listed
    module inside it is still checked, and its legacy containers remain exempt.
    A reported folder is walked on as well, so the code folders nested inside it are named too.

    `mode` is the folder the walk is in: the package root ("root"), a module root ("module"), one of
    a module's three layers ("layer") or a listed legacy folder ("legacy"). Only the root, a module
    root and a layer report a plain folder of code; the legacy subtree allows the code around it.
    """
    unlisted = []

    def report(folder):
        unlisted.append(folder.relative_to(root).as_posix())

    def walk(folder, prefix, mode):
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or child.name == "__pycache__":
                continue
            name = f"{prefix}.{child.name}"
            if name in modules:
                walk(child, name, "module")
            elif name in legacy_folders:
                walk(child, name, "legacy")
            elif mode == "module" and child.name in LAYERS:
                # The module's three layers are its own code, whatever they hold.
                walk(child, name, "layer")
            elif any(module.startswith(name + ".") for module in modules):
                # Outside legacy, a container must be a namespace without its own code.
                if mode != "legacy" and ((child / "__init__.py").is_file() or _has_code_files(child, name, modules)):
                    report(child)
                walk(child, name, mode)
            elif mode == "layer":
                # A layer's folders are not modules: a folder of code inside it is unlisted unless
                # it is a listed module, a listed legacy folder or a namespace container of one.
                if _has_code(child):
                    report(child)
                    walk(child, name, "root")
                else:
                    walk(child, name, mode)
            elif mode == "legacy":
                # A listed legacy folder allows the code around it.
                walk(child, name, mode)
            elif _has_code(child):
                report(child)
                walk(child, name, "root")

    walk(Path(root, package), package, "root")
    return unlisted


def check(root, contexts, workdir):
    """Check the folders of the package and the import contracts under `root`; return (passed, output).

    A folder of code that is neither a listed module, a listed legacy folder, nor one of the three layers
    of a listed module fails the check, at any depth under the package; a folder that holds a listed
    module is a container and is allowed only when it is a namespace (no `__init__.py` and no source
    code of its own). Everything under a listed legacy folder is legacy, but a listed module inside it
    is still checked, and its legacy containers remain exempt.
    """
    contexts_text = Path(contexts).read_text("utf-8")
    modules, legacy = read_contexts(contexts_text)
    if not modules and not legacy:
        return False, "the contexts list no module and no legacy folder"
    missing = [name for name in modules if not exists(root, name)]
    modules = modules + [name for name in read_planned(contexts_text) if exists(root, name)]   # a planned module is checked once it exists
    folders = legacy_folders(contexts_text)
    package = (modules or legacy)[0].split(".")[0]
    package_dir = Path(root, package)
    if package_dir.is_dir() and (modules or package not in folders):
        unlisted = scan_folders(root, package, modules, folders)
        if unlisted:
            return False, "Unlisted code folders: " + ", ".join(unlisted)
    if missing:
        return False, "Listed modules missing from the tree: " + ", ".join(missing)
    rules = contracts(root, modules, legacy)
    if not rules:
        return False, "the check built no import rule: no listed module has a layer to check"
    ini = Path(workdir) / "boundaries.ini"
    ini.write_text(config(rules, package, namespace_roots(root, modules)), "utf-8")
    done = subprocess.run([sys.executable, "-c", RUN, str(ini), "--no-cache", "--no-logo"],
                          cwd=root, env={**os.environ, "PYTHONPATH": str(root)}, capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr
