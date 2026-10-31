"""One-off: replace `from ... import *` with explicit imports.

Uses symtable to find, per module, the names each scope resolves from module
level (i.e. exactly what the wildcard was providing), then re-emits those names
grouped by their real home: stdlib module, typing, PyQt5 submodule, or the
project module that actually defines them.

Re-exporting modules are followed to their origin (e.g. utils re-exported
config's constants through its own wildcard; those names must now come from
config directly, not from utils).

Names that resolve nowhere are reported: those are latent NameErrors.
"""
import ast
import builtins
import importlib
import os
import symtable
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Importing these modules touches logs/settings; keep it off the real profile.
os.environ["USERPROFILE"] = tempfile.mkdtemp(prefix="megaoke_wildcard_")
os.environ["HOME"] = os.environ["USERPROFILE"]

# Everything that currently has `from ... import *` and every module we may need
# to resolve a name against (providers include re-exporting modules).
TARGETS = [
    "megaoke.core.utils",
    "megaoke.db.parsers",
    "megaoke.media.audio",
    "megaoke.ui.dialogs",
    "megaoke.ui.painter",
    "megaoke.ui.setup_screen",
    "megaoke.app",
]
PROVIDERS = [
    "megaoke.core.config",
    "megaoke.core.utils",
    "megaoke.db.parsers",
    "megaoke.media.audio",
    "megaoke.ui.dialogs",
    "megaoke.ui.painter",
    "megaoke.ui.setup_screen",
]

IGNORED = {"__compiled__", "__file__", "__name__", "__doc__", "__spec__", "__package__"}
STDLIB_OK = {"typing"}
PYQT_PREFIX = "PyQt5."


def module_path(dotted):
    return os.path.join(ROOT, *dotted.split(".")) + ".py"


def parse_module(dotted):
    path = module_path(dotted)
    with open(path, "r", encoding="utf-8") as fh:
        source = fh.read()
    return path, source, ast.parse(source, filename=path)


def defined_names(source, path):
    """Names the module binds itself (explicit imports, assignments, defs)."""
    table = symtable.symtable(source, path, "exec")
    return {sym.get_name() for sym in table.get_symbols()
            if sym.is_assigned() or sym.is_imported()}


def wildcard_parents(tree):
    return [node.module for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
            and any(a.name == "*" for a in node.names)]


def import_homes(tree):
    homes = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    homes[alias.asname or alias.name] = node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                homes[alias.asname or alias.name.split(".")[0]] = "stdlib-import"
    return homes


def needed_globals(source, path):
    """Names every scope resolves from module level, minus what the file defines."""
    table = symtable.symtable(source, path, "exec")
    module_defined = {sym.get_name() for sym in table.get_symbols()
                      if sym.is_assigned() or sym.is_imported()}
    referenced = set()

    def walk(tbl):
        for sym in tbl.get_symbols():
            if sym.is_global() and sym.is_referenced():
                referenced.add(sym.get_name())
        for child in tbl.get_children():
            walk(child)

    walk(table)
    return referenced - module_defined - set(dir(builtins))


def format_block(groups, indent=""):
    out = []
    for home in sorted(groups):
        names = sorted(groups[home])
        if home == "import":
            out.extend(f"{indent}import {name}" for name in names)
            continue
        flat = ", ".join(names)
        if len(flat) + len(home) + 12 <= 96:
            out.append(f"{indent}from {home} import {flat}")
            continue
        out.append(f"{indent}from {home} import (")
        line = indent + "    "
        for i, name in enumerate(names):
            piece = name + (", " if i < len(names) - 1 else ",")
            if len(line) + len(piece) > 96:
                out.append(line.rstrip())
                line = indent + "    "
            line += piece
        out.append(line.rstrip())
        out.append(f"{indent})")
    return out


def main():
    modules = {}
    homes = {}
    defined = {}
    parents = {}
    for name in PROVIDERS:
        path, source, tree = parse_module(name)
        modules[name] = (path, source, tree)
        homes[name] = import_homes(tree)
        defined[name] = defined_names(source, path)
        parents[name] = wildcard_parents(tree)

    namespaces = {name: vars(importlib.import_module(name)) for name in PROVIDERS}

    def origin_of(name, provider, seen=()):
        """Which module actually provides `name` (following wildcard re-exports)?"""
        if name in defined.get(provider, set()):
            return provider
        for parent in parents.get(provider, []):
            if parent in namespaces and name in namespaces[parent] and parent not in seen:
                return origin_of(name, parent, seen + (provider,))
        return provider

    total_unresolved = 0
    for target in TARGETS:
        if target not in modules:
            path, source, tree = parse_module(target)
            modules[target] = (path, source, tree)
        path, source, tree = modules[target]
        lines = source.splitlines(keepends=True)
        present = []
        indices = []
        for i, line in enumerate(lines):
            stripped = line.split("#", 1)[0].strip()
            if stripped.startswith("from ") and stripped.endswith(" import *"):
                src = stripped[len("from "):-len(" import *")].strip()
                if src in PROVIDERS:
                    present.append(src)
                    indices.append(i)
        if not indices:
            print(f"{target}: no wildcards")
            continue

        groups = {}
        unresolved = []
        for name in sorted(needed_globals(source, path)):
            if name in IGNORED or name.startswith("__"):
                continue
            provider = None
            for candidate in reversed(present):
                if name in namespaces[candidate]:
                    provider = candidate
                    break
            if provider is None:
                unresolved.append(name)
                continue

            origin = origin_of(name, provider)
            value = namespaces[origin][name]
            home = homes[origin].get(name)

            if isinstance(value, types.ModuleType):
                groups.setdefault("import", []).append(name)
            elif home in (None, "mido", "vlc", "stdlib-import"):
                # Keep optional third-party names on the module that guards them.
                groups.setdefault(origin, []).append(name)
            elif home in STDLIB_OK or home.startswith(PYQT_PREFIX):
                groups.setdefault(home, []).append(name)
            else:
                groups.setdefault(origin, []).append(name)

        block = format_block(groups)
        new_lines = []
        first = indices[0]
        removal = set(indices[1:])
        for i, line in enumerate(lines):
            if i == first:
                new_lines.extend(entry + "\n" for entry in block)
            elif i in removal:
                continue
            else:
                new_lines.append(line)

        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("".join(new_lines))

        count = sum(len(v) for v in groups.values())
        print(f"{target}: {len(indices)} wildcard(s) -> {count} explicit names")
        for name in unresolved:
            print(f"    ?? unresolved: {name}")
            total_unresolved += 1

    print(f"\ntotal unresolved: {total_unresolved}")


if __name__ == "__main__":
    main()
