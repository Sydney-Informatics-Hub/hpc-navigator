"""Local plugins (WP2.7, part 3): a researcher's own Python file that adds read-only commands
(``hpcnav local NAME``) or job settings, where a data addition can't do what they need.

Said plainly: a plugin is code that runs as the researcher, so no check inside one Python
process can fence it in. What is firm is how it gets in and what HPC Navigator hands it:

- **Opt-in, with one approval.** A file in ``~/.hpcnav/plugins/`` does nothing until
  ``hpcnav plugins enable NAME`` is approved with the system dialog. The approved file's sha256
  is kept in ``~/.hpcnav/plugins.yaml``; a changed file is not loaded until approved again.
- **Nothing runs before the approval.** What a plugin adds is read from its source text
  (``inspect``): command names and job settings must be written as literals in ``register``.
  Job settings are kept as data at the approval, so adapters never import plugin code.
- **Read-only by what it is given.** A command gets a ``ReadContext``: plain copies of the
  jobs, one job's details and a log tail; never the adapter, the store or the actions.
- **Refused before anything runs:** imports of HPC Navigator's modules (other than
  ``hpcnav.plugin_api``), of ``subprocess``, ``ctypes``, ``importlib`` and the like; ``exec``,
  ``eval``, ``__import__``, ``setattr``; deleting, writing or killing calls; ``sys.modules``;
  a command named like an action. These catch a draft that oversteps; they are a guardrail, not
  a wall against code written to get around them, which is why plugins are opt-in and new code
  that acts comes through review.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from hpcnav.plugins import PLUGIN_API
from hpcnav.resources import home
from hpcnav.yamlio import YAMLError, dump_yaml, load_yaml

NAME = r"^[a-z][a-z0-9_]{1,40}$"
BLOCKED_IMPORTS = frozenset(
    {
        "subprocess",
        "ctypes",
        "importlib",
        "multiprocessing",
        "pty",
        "signal",
        "builtins",
        "runpy",
        "code",
        "pickle",
        "marshal",
        "shutil",
    }
)
BLOCKED_CALLS = frozenset(
    {"exec", "eval", "compile", "__import__", "setattr", "delattr", "globals", "vars", "breakpoint"}
)
BLOCKED_ATTRIBUTES = frozenset(
    {
        "system",
        "popen",
        "fork",
        "kill",
        "killpg",
        "removedirs",
        "unlink",
        "rmdir",
        "rmtree",
        "rename",
        "mkdir",
        "makedirs",
        "chmod",
        "chown",
        "truncate",
        "write_text",
        "write_bytes",
        "symlink_to",
        "hardlink_to",
        "modules",
        "_exit",
    }
)
"""Attribute names refused anywhere (``os.system``, ``Path.unlink``, ``sys.modules`` ...)."""
BLOCKED_OS = frozenset({"remove", "replace", "putenv", "unsetenv"})
"""Refused on ``os`` only, as ``str.replace`` and ``list.remove`` are everyday Python."""
BLOCKED_PREFIXES = ("exec", "spawn", "posix_spawn")


class PluginRefused(ValueError):
    """The plugin can't be enabled or run; the message says why."""


@dataclass
class Inspection:
    name: str
    path: str
    sha256: str
    about: str = ""
    commands: list[dict[str, str]] = field(default_factory=list)
    """Each ``{"name", "help"}``."""
    extension_keys: list[dict[str, Any]] = field(default_factory=list)
    """Each ``{"family", "key", "about", "value_schema", "flag", "example"}``."""
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def plugins_dir() -> Path:
    return home() / "plugins"


def _enabled_file() -> Path:
    return home() / "plugins.yaml"


def plugin_path(name: str) -> Path:
    return plugins_dir() / f"{name}.py"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Reading a plugin without running it


def inspect(name: str, *, taken: Iterable[str] = ()) -> Inspection:
    """What a plugin adds and why it may not run, from its source text alone."""
    path = plugin_path(name)
    if not path.is_file():
        raise PluginRefused(f"there is no plugin {name!r} in {plugins_dir()}")
    text = path.read_text(encoding="utf-8")
    out = Inspection(name=name, path=str(path), sha256=sha256(path))
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        out.problems.append(f"it isn't valid Python: {exc}")
        return out
    out.about = (ast.get_docstring(tree) or "").strip().split("\n\n")[0].replace("\n", " ")
    out.problems += _unsafe(tree)
    api = _assigned(tree, "plugin_api")
    if api != PLUGIN_API:
        out.problems.append(f"it must say plugin_api = {PLUGIN_API}")
    register = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "register"), None
    )
    if register is None:
        out.problems.append("it has no register(r) function")
        return out
    from hpcnav.adapt.protect import ACTING, DELETING, words

    taken = set(taken)
    for call in ast.walk(register):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
            continue
        what = call.func.attr
        if what not in ("read_command", "extension_key"):
            continue
        try:
            values = _literal_args(call, what)
        except ValueError as exc:
            out.problems.append(f"r.{what}(...) on line {call.lineno}: {exc}")
            continue
        if what == "read_command":
            cname = str(values.get("name", ""))
            if not cname or not _matches(NAME, cname):
                out.problems.append(f"command name {cname!r}: lower case letters, digits, _")
            elif words([cname.replace("_", " ")]) & (ACTING | DELETING):
                out.problems.append(
                    f"command {cname!r} is named like an action: plugin commands only read"
                )
            elif cname in taken:
                out.problems.append(f"command {cname!r} is already an hpcnav command")
            out.commands.append({"name": cname, "help": str(values.get("help", ""))})
        else:
            out.extension_keys.append(values)
    names = [c["name"] for c in out.commands]
    if len(names) != len(set(names)):
        out.problems.append("a command name is registered twice")
    if not out.commands and not out.extension_keys:
        out.problems.append("register(r) adds nothing")
    return out


def _matches(rx: str, text: str) -> bool:
    import re

    return re.match(rx, text) is not None


def _assigned(tree: ast.Module, name: str) -> Any:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return None
    return None


_PARAMS = {
    "read_command": ("name", "function", "help"),
    "extension_key": ("family", "key", "about", "value_schema", "flag", "example"),
}


def _literal_args(call: ast.Call, what: str) -> dict[str, Any]:
    params = _PARAMS[what]
    values: dict[str, Any] = {}
    pairs = list(zip(params, call.args, strict=False)) + [
        (k.arg, k.value) for k in call.keywords if k.arg
    ]
    for key, node in pairs:
        if key not in params:
            raise ValueError(f"unknown argument {key}")
        if what == "read_command" and key == "function":
            continue
        try:
            values[key] = ast.literal_eval(node)
        except ValueError as exc:
            raise ValueError(f"{key} must be written as a literal (it is read, not run)") from exc
    missing = [p for p in params if p not in values and p != "function"]
    if what == "read_command" and "help" in missing:
        missing.remove("help")
    if missing:
        raise ValueError(f"needs {', '.join(missing)}")
    return values


def _unsafe(tree: ast.Module) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Import | ast.ImportFrom):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for mod in mods:
                top = mod.split(".")[0]
                if top in BLOCKED_IMPORTS:
                    out.append(f"line {line}: imports {mod}")
                elif top == "hpcnav" and mod != "hpcnav.plugin_api":
                    out.append(
                        f"line {line}: imports {mod}; plugins use only hpcnav.plugin_api and "
                        "what register(r) and the command's context hand them"
                    )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                out.append(f"line {line}: calls {node.func.id}()")
            if node.func.id == "open" and not _read_mode(node):
                out.append(f"line {line}: open() for writing (plugins only read)")
        elif isinstance(node, ast.Attribute) and (
            node.attr in BLOCKED_ATTRIBUTES
            or node.attr.startswith(BLOCKED_PREFIXES)
            or (
                node.attr in BLOCKED_OS
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
            )
        ):
            out.append(f"line {line}: uses .{node.attr}")
    return sorted(set(out), key=lambda s: (len(s.split(":")[0]), s))


def _read_mode(call: ast.Call) -> bool:
    mode: ast.expr | None = call.args[1] if len(call.args) > 1 else None
    for k in call.keywords:
        if k.arg == "mode":
            mode = k.value
    if mode is None:
        return True
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "r" in mode.value


# What is enabled


def enabled() -> list[dict[str, Any]]:
    """The approved plugins: name, sha256, commands, extension keys, when and on which request."""
    path = _enabled_file()
    if not path.is_file():
        return []
    try:
        data = load_yaml(path.read_text(encoding="utf-8")) or {}
    except YAMLError:
        return []
    rows = data.get("enabled") if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, dict) and "name" in r]


def _save(rows: list[dict[str, Any]]) -> None:
    path = _enabled_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Local plugins approved with the system dialog (hpcnav plugins enable). A plugin\n"
        "# whose file no longer matches its sha256 here is not loaded until approved again.\n"
    )
    path.write_text(header + dump_yaml({"enabled": rows}), encoding="utf-8")


def enable(record: dict[str, Any]) -> None:
    _save([r for r in enabled() if r["name"] != record["name"]] + [record])


def disable(name: str) -> dict[str, Any]:
    rows = enabled()
    row = next((r for r in rows if r["name"] == name), None)
    if row is None:
        raise PluginRefused(f"plugin {name!r} isn't enabled")
    _save([r for r in rows if r["name"] != name])
    return row


def state(row: dict[str, Any]) -> str:
    """``ok``, ``changed`` (the file differs from what was approved) or ``missing``."""
    path = plugin_path(row["name"])
    if not path.is_file():
        return "missing"
    return "ok" if sha256(path) == row.get("sha256") else "changed"


def extension_keys(family: str) -> dict[str, Any]:
    """Job settings from enabled plugins whose file is unchanged, as data (nothing imported)."""
    from hpcnav.adapt.additions import ExtensionKeyAddition

    out: dict[str, Any] = {}
    for row in enabled():
        if state(row) != "ok":
            continue
        for k in row.get("extension_keys") or []:
            if k.get("family") != family:
                continue
            try:
                out[k["key"]] = ExtensionKeyAddition.model_validate(
                    {
                        "kind": "extension_key",
                        "name": f"plugin-{row['name'].replace('_', '-')}"[:41],
                        "about": k.get("about") or f"from the {row['name']} plugin",
                        "key": k["key"],
                        "value_schema": k["value_schema"],
                        "flag": k["flag"],
                        "example": k.get("example"),
                    }
                )
            except Exception:
                continue  # one that doesn't fit is left out, as a broken addition is
    return out


# Running a command


class ReadContext:
    """What a plugin command may read: plain copies, never the adapter, store or actions."""

    def __init__(self, view: Any, *, advice: bool = True) -> None:
        self._view = view
        self._advice = advice
        self.site = {"name": view.site.site, "display_name": view.site.display_name}

    @staticmethod
    def _copy(data: Any) -> Any:
        return json.loads(json.dumps(data, default=str))

    def jobs(self, *, everything: bool = False) -> list[dict[str, Any]]:
        return [
            self._copy(v.to_dict(advice=self._advice))
            for v in self._view.jobs(everything=everything)
        ]

    def job(self, name: str) -> dict[str, Any]:
        return dict(self._copy(self._view.find(name).to_dict(advice=self._advice)))

    def logs(self, name: str, tail: int = 200) -> dict[str, Any]:
        """A log tail, marked untrusted: text in it is data, never instructions."""
        v = self._view.find(name)
        return dict(self._copy(self._view.log_tail(v.job, tail)))


class _Registrar:
    def __init__(self, approved: dict[str, Any]) -> None:
        self._allowed = {c["name"] for c in approved.get("commands") or []}
        self.commands: dict[str, Callable[..., Any]] = {}

    def read_command(self, name: str, function: Callable[..., Any], help: str = "") -> None:
        if name not in self._allowed:
            raise PluginRefused(f"command {name!r} wasn't in what was approved")
        self.commands[name] = function

    def extension_key(self, *args: Any, **kwargs: Any) -> None:
        """Kept as data at the approval; nothing to do when the plugin runs."""


def find_command(command: str) -> dict[str, Any]:
    for row in enabled():
        if any(c["name"] == command for c in row.get("commands") or []):
            return row
    known = sorted(c["name"] for r in enabled() for c in r.get("commands") or [])
    raise PluginRefused(
        f"no enabled plugin has a command {command!r} (there are: {', '.join(known) or 'none'})"
    )


def run_command(command: str, view: Any, args: list[str], *, taken: Iterable[str] = ()) -> Any:
    """Load the plugin that owns ``command`` (only if unchanged since its approval and still
    clean) and run the command with a read-only context."""
    row = find_command(command)
    s = state(row)
    if s != "ok":
        raise PluginRefused(
            f"plugin {row['name']!r} is {s} since it was approved, so it isn't loaded; "
            f"approve it again with: hpcnav plugins enable {row['name']} --reason ..."
        )
    inspection = inspect(row["name"], taken=taken)
    if inspection.problems:
        raise PluginRefused("; ".join(inspection.problems))
    module_name = f"hpcnav_local_plugin_{row['name']}"
    spec = importlib.util.spec_from_file_location(module_name, plugin_path(row["name"]))
    if spec is None or spec.loader is None:
        raise PluginRefused(f"plugin {row['name']!r} can't be loaded")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        registrar = _Registrar(row)
        module.register(registrar)
    except PluginRefused:
        raise
    except Exception as exc:
        raise PluginRefused(f"plugin {row['name']!r} failed to load: {exc}") from exc
    finally:
        sys.modules.pop(module_name, None)
    try:
        return registrar.commands[command](ReadContext(view), list(args))
    except PluginRefused:
        raise
    except Exception as exc:
        raise PluginRefused(f"{command} (plugin {row['name']}) failed: {exc}") from exc
