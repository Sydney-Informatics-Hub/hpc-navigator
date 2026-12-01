"""``hpcnav setup``: one command that sets HPC Navigator up for a researcher, through their AI app.

The researcher never sees a terminal, so the command never prompts. Each run works out the next
question from the answers given so far (``--institution``, ``--site``, ``--has-access``,
``--answer ID=VALUE``) and returns it with its choices; the agent asks it in the chat and runs
setup again with the answer. In order:

1. Which institution (from the institution pages, ``hpcnav.institutions``); remembered in
   ``~/.hpcnav/config.yaml``. It is asked, never worked out from an email or the machine.
2. Which of its facilities, when more than one has an HPC Navigator site.
3. Whether they have access yet. If not, the route in, and setup stops there.
4. The site's own questions (``pack/setup.yaml``): the project, the storage folders.
5. Which AI app, unless the app that ran the command says so itself.

Then, with ``--run``: the site config (the template filled in, or the existing one updated),
the agent files where the app reads them, and ``hpcnav doctor``. Without ``--run`` it only says
what it would do. Run again with the same answers, it changes nothing.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from hpcnav import domains
from hpcnav import institutions as inst
from hpcnav.site import add_site, available_sites, site_folder, site_pack, user_sites_dir
from hpcnav.site.config import SiteConfigError, load_site_config, parse_site_config
from hpcnav.site.pack import SetupQuestion
from hpcnav.yamlio import YAMLError, dump_yaml, load_yaml

NOT_LISTED = "none"
APPS = ("claude", "codex")


class SetupError(ValueError):
    pass


@dataclass(frozen=True)
class Choice:
    value: str
    label: str
    about: str | None = None


@dataclass(frozen=True)
class Question:
    id: str
    ask: str
    answer_with: str
    """The option that carries the answer, with VALUE where it goes."""
    choices: list[Choice] = field(default_factory=list)
    help: str | None = None
    suggested: str | None = None


@dataclass
class Answers:
    institution: str | None = None
    site: str | None = None
    has_access: bool | None = None
    values: dict[str, str] = field(default_factory=dict)
    """Answers to the site's own questions, by question id."""
    app: str | None = None
    """``claude``, ``codex`` or ``none``."""


@dataclass
class Plan:
    answers: Answers
    question: Question | None = None
    stopped: str | None = None
    """Why setup can't go on yet (no access, nothing to set up), in plain words."""
    institution: inst.Institution | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    """Config field -> the value to write."""
    used_defaults: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.question is None and self.stopped is None and self.answers.site is not None

    def command(self) -> str:
        """The setup command with the answers so far, for the agent's next run."""
        a = self.answers
        parts = ["hpcnav setup"]
        if a.institution:
            parts.append(f"--institution {a.institution}")
        if a.site:
            parts.append(f"--site {a.site}")
        if a.has_access is not None:
            parts.append("--has-access" if a.has_access else "--no-access")
        parts += [f"--answer {k}={_quote(v)}" for k, v in a.values.items()]
        if a.app:
            parts.append(f"--app {a.app}")
        return " ".join(parts)


def _quote(value: str) -> str:
    return (
        value
        if re.fullmatch(r"[A-Za-z0-9_./:@+-]+", value)
        else "'" + value.replace("'", "'\\''") + "'"
    )


def app_from(agent_app: str | None) -> str | None:
    """``claude`` or ``codex`` from the app ``hpcnav.agents.detect`` names."""
    if not agent_app:
        return None
    return next((a for a in APPS if agent_app.startswith(a)), None)


def plan(given: Answers, *, detected_app: str | None = None) -> Plan:
    """The next question, or everything needed to run. Raises SetupError for a wrong answer."""
    a = Answers(
        institution=given.institution or _remembered(),
        site=given.site,
        has_access=given.has_access,
        values=dict(given.values),
        app=given.app or app_from(detected_app),
    )
    p = Plan(a)
    pages = [x for x in inst.listed() if x.institution is not None]
    sites = {s.name for s in available_sites()}

    # 1. The institution
    if a.institution is None:
        p.question = Question(
            "institution",
            "Which university or institute do you belong to?",
            "--institution VALUE",
            [Choice(x.id, x.institution.name) for x in pages if x.institution is not None]
            + [Choice(NOT_LISTED, "Not listed", "choose a cluster directly")],
            help="HPC Navigator lists the clusters it can set up for each one. Only the "
            "researcher can say which is theirs.",
        )
        return p
    if a.institution != NOT_LISTED:
        page = next((x.institution for x in pages if x.id == a.institution), None)
        if page is None:
            known = ", ".join(x.id for x in pages) or "none"
            raise SetupError(
                f"no institution page called {a.institution!r} (there are: {known}, "
                f"or {NOT_LISTED})"
            )
        p.institution = page

    # 2. The facility, as an HPC Navigator site
    offered = [f for f in p.institution.facilities if f.site in sites] if p.institution else []
    if a.site is None:
        if p.institution and len(offered) == 1:
            a.site = offered[0].site
        elif p.institution and not offered:
            p.stopped = (
                f"None of {p.institution.name}'s facilities can be set up in HPC Navigator yet: "
                + "; ".join(f.name for f in p.institution.facilities)
                + ". Choose a cluster directly with --institution none, or ask your research "
                "computing team to add theirs (institutions/README.md in HPC Navigator)."
            )
            return p
        else:
            choices = (
                [Choice(f.site or "", f.name, f.eligible or f.about) for f in offered]
                if p.institution
                else [Choice(s.name, _display_name(s.name)) for s in available_sites()]
            )
            p.question = Question(
                "site", "Which cluster do you want to use?", "--site VALUE", choices
            )
            return p
    if a.site not in sites:
        raise SetupError(
            f"HPC Navigator has no site called {a.site!r} (there are: {', '.join(sorted(sites))})"
        )
    facility = next((f for f in offered if f.site == a.site), None)
    if p.institution and facility is None:
        p.warnings.append(f"{p.institution.name}'s page doesn't list {a.site}")

    # 3. Access
    current = _current(a.site)
    if current is not None:
        a.has_access = a.has_access if a.has_access is not None else True
    name = facility.name if facility else a.site
    if a.has_access is None:
        p.question = Question(
            "access",
            f"Do you already have access to {name}?",
            "--has-access|--no-access",
            [Choice("--has-access", "Yes"), Choice("--no-access", "Not yet")],
            help=facility.eligible if facility else None,
        )
        return p
    if a.has_access is False:
        route = (facility.access if facility else None) or "see the site's access page"
        more = f" More: {facility.url}" if facility and facility.url else ""
        p.stopped = (
            f"First get access to {name}. {route}{more} Once you have it, run setup again "
            "with --has-access."
        )
        return p

    # 4. The site's own questions
    questions = site_pack(a.site).setup
    ids = {q.id for q in questions}
    unknown = sorted(set(a.values) - ids)
    if unknown:
        raise SetupError(
            f"{a.site} asks no question called {', '.join(unknown)} "
            f"(its questions: {', '.join(sorted(ids)) or 'none'})"
        )
    filled: dict[str, str] = {}
    kept: dict[str, Any] = {}
    """Fields the researcher's config already holds, kept as they are (several projects)."""
    for q in questions:
        value = a.values.get(q.id)
        if value is not None:
            value = value.strip()
            if not value or "\n" in value:
                raise SetupError(f"the answer to {q.id} must be one line of text")
            if q.pattern and not re.search(q.pattern, value):
                raise SetupError(f"{value!r} doesn't look right for {q.id}: {q.ask}")
            filled[q.id] = value
            continue
        have = _get(current, q.field) if current is not None else None
        if have:
            filled[q.id] = str(_first(have))
            kept[q.field] = have
            continue
        default = _default(q, filled)
        if default is not None and q.source.drives_behaviour:
            filled[q.id] = default
            p.used_defaults.append(q.id)
            continue
        p.question = Question(q.id, q.ask, f"--answer {q.id}=VALUE", help=q.help, suggested=default)
        return p
    p.fields = {q.field: kept.get(q.field) or _typed(q, filled[q.id], a.site) for q in questions}

    # 5. The AI app
    if a.app is None:
        p.question = Question(
            "app",
            "Which AI app do you use HPC Navigator from?",
            "--app VALUE",
            [
                Choice("claude", "Claude (the desktop app or Claude Code)"),
                Choice("codex", "Codex"),
                Choice("none", "Neither: no agent files"),
            ],
        )
        return p
    if a.app not in (*APPS, "none"):
        raise SetupError(f"--app is one of {', '.join(APPS)} or none, not {a.app!r}")
    return p


def _display_name(site: str) -> str:
    folder = site_folder(site)
    try:
        return load_site_config(folder / "site.yaml")[0].display_name if folder else site
    except SiteConfigError:
        return site


def _remembered() -> str | None:
    value = domains.setting("institution")
    return str(value) if value else None


def _current(site: str) -> dict[str, Any] | None:
    """The researcher's config for the site, as data, if they have one."""
    path = user_sites_dir() / f"{site}.yaml"
    if not path.is_file():
        return None
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _get(data: Any, dotted: str) -> Any:
    for key in dotted.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _first(value: Any) -> Any:
    return (value[0] if value else None) if isinstance(value, list) else value


def _default(q: SetupQuestion, filled: Mapping[str, str]) -> str | None:
    if q.default is None:
        return None
    try:
        return q.default.format_map(dict(filled))
    except (KeyError, IndexError, ValueError):
        return None


def _typed(q: SetupQuestion, value: str, site: str) -> Any:
    """A list field (``scheduler.projects``) gets a list, as the template has it."""
    folder = site_folder(site)
    template = load_yaml((folder / "site.yaml").read_text(encoding="utf-8")) if folder else {}
    return [value] if isinstance(_get(template, q.field), list) else value


# Writing the config


@dataclass(frozen=True)
class ConfigChange:
    path: Path
    action: str
    """``create``, ``update`` or ``unchanged``."""
    changed: list[str]


def site_config_text(site: str, fields: Mapping[str, Any]) -> tuple[Path, str | None, str]:
    """(path, the text now or None, the text to write): the researcher's config if they have
    one, else the site's template, with the fields filled in. The template's comments stay
    where a field is a line of its own; otherwise the file is written out plainly."""
    path = user_sites_dir() / f"{site}.yaml"
    old = path.read_text(encoding="utf-8") if path.is_file() else None
    if old is None:
        folder = site_folder(site)
        if folder is None:
            raise SetupError(f"no site called {site!r}")
        base = (folder / "site.yaml").read_text(encoding="utf-8")
    else:
        base = old
    text = base
    for dotted, value in fields.items():
        edited = _set_line(text, dotted.split("."), value)
        text = edited if edited is not None else text
    if not _holds(text, fields):
        data = load_yaml(base)
        for dotted, value in fields.items():
            _set(data, dotted.split("."), value)
        text = f"# {site}: your HPC Navigator settings, written by `hpcnav setup`.\n" + dump_yaml(
            data
        )
    try:
        parse_site_config(load_yaml(text), source=path)
    except (SiteConfigError, YAMLError) as exc:
        raise SetupError(f"these answers don't make a valid config: {exc}") from exc
    return path, old, text


def write_site_config(site: str, fields: Mapping[str, Any], *, dry: bool) -> ConfigChange:
    path, old, text = site_config_text(site, fields)
    before = load_yaml(old) if old is not None else {}
    changed = [f for f, v in fields.items() if _get(before, f) != v]
    if old == text:
        return ConfigChange(path, "unchanged", [])
    if not dry:
        if old is None:
            add_site(site)  # checks the template, as `hpcnav site add` does
        else:
            path.with_name(path.name + ".bak").write_text(old, encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        load_site_config(path)
    return ConfigChange(path, "create" if old is None else "update", changed)


_KEY = re.compile(r"^(?P<indent> *)(?P<key>[A-Za-z0-9_-]+):(?P<rest>.*)$")


def _flow(value: Any) -> str:
    dumped: str = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=10**6)
    return dumped.strip().removesuffix("...").strip()


def _set_line(text: str, path: list[str], value: Any) -> str | None:
    """Replace the value on the line that holds ``path``, keeping its comment."""
    lines = text.splitlines(keepends=True)
    stack: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = _KEY.match(line.rstrip("\n"))
        if not m:
            continue
        indent = len(m["indent"])
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, m["key"]))
        if [k for _, k in stack] == path:
            comment = re.search(r"\s+#.*$", m["rest"])
            tail = comment.group(0) if comment else ""
            lines[i] = f"{m['indent']}{m['key']}: {_flow(value)}{tail}\n"
            return "".join(lines)
    return None


def _holds(text: str, fields: Mapping[str, Any]) -> bool:
    try:
        data = load_yaml(text)
    except YAMLError:
        return False
    return all(_get(data, f) == v for f, v in fields.items())


def _set(data: dict[str, Any], path: list[str], value: Any) -> None:
    for key in path[:-1]:
        if not isinstance(data.get(key), dict):
            data[key] = {}
        data = data[key]
    data[path[-1]] = value


def remember_institution(institution: str | None, *, dry: bool) -> bool:
    """True when it changed."""
    if institution in (None, NOT_LISTED) or domains.setting("institution") == institution:
        return False
    if not dry:
        domains.save_setting("institution", institution)
    return True
