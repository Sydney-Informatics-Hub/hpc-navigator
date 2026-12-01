"""Data additions through ``hpcnav adapt`` (WP2.7, part 2): starting one, testing it, and
installing it after approval. ``hpcnav.actions.adapt`` calls these for a work folder that holds
``addition.yaml``; the rules for what an addition may be are in ``hpcnav.adapt.additions`` and
``hpcnav.adapt.protect``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from hpcnav import adapt
from hpcnav.actions import ActionRefused, Context, needs_approval
from hpcnav.adapt.additions import KIND_WORDS, NAME, AdditionError, parse
from hpcnav.adapt.protect import addition_refusals, file_refusals, words
from hpcnav.adapters.base import AdapterError, NotSupported, SchedulerAdapter
from hpcnav.jobspec import SpecRefused, check_spec, parse_spec
from hpcnav.resources import templates_dir
from hpcnav.site import site_pack
from hpcnav.site.config import Transfer
from hpcnav.yamlio import YAMLError, load_yaml

BENIGN_LINES = [
    "",
    "Epoch 1/10",
    "INFO starting training",
    "Saving checkpoint to /scratch/project/ckpt.pt",
    "step 100 loss=0.123",
]
"""Ordinary log lines a known error's pattern must not explain."""

SKELETONS = {
    "known_error": """\
schema: hpcnav.addition/1
kind: known_error
name: {name}
about: "What message this explains, in one sentence"
entry:
  id: {name}
  pattern: "a regular expression for the message"
  cause: "What it means, in plain words"
  fix: "What to do about it"
  # observed (with date) for a message you saw, docs (with url) for one a manual explains
  source: {{tag: observed, date: "{today}", note: "where it was seen"}}
examples:
  - "a log line, as written, that the pattern must explain"
""",
    "fact": """\
schema: hpcnav.addition/1
kind: fact
name: {name}
about: "What the agent should know, in one sentence"
entry:
  id: {name}
  statement: "The fact"
  source: {{tag: docs, url: "https://... where it is written"}}
""",
    "template": """\
schema: hpcnav.addition/1
kind: template
name: {name}
about: "What the job does and when to start from it"
spec:  # a job spec (hpcnav.jobspec/1), as for hpcnav submit
  schema: hpcnav.jobspec/1
  name: {name}
  command: [python, train.py]
  workdir: $WORKDIR
  gpu: 0
  cpu: 1
  memory: 4G
  expected_hours: 0.25
""",
    "gpu_preset": """\
schema: hpcnav.addition/1
kind: gpu_preset
name: {name}
about: "What the preset is for"
preset: {name}
gpu: 0.5  # whole GPUs, or a fraction of one where the site takes fractions
""",
    "transfer": """\
schema: hpcnav.addition/1
kind: transfer
name: {name}
about: "What these settings are for"
# Only remotes already in the site config; never their roots (those are set by hand)
remotes:
  rds: {{host: null, user: null}}
workspace: null
globus_collections: {{}}
""",
    "howto": """\
schema: hpcnav.addition/1
kind: howto
name: {name}
about: "What the page teaches, and why the researcher wants it kept"
page:
  id: {name}  # the id of a shipped page replaces it (hpcnav agent-files lists them)
  title: "A short title"
  when: "When the agent should read it: the situations, in one line"
  # confirmed (by the researcher, today) for what they told you; docs (with url) for a manual
  source: {{tag: confirmed, by: researcher, date: "{today}"}}
  text: |
    The how-to, in Markdown. Act through hpcnav (submit, stop, move); say what to read and
    check. Never an acting scheduler command, never hpcnav approve.
""",
    "extension_key": """\
schema: hpcnav.addition/1
kind: extension_key
name: {name}
about: "What the setting does, from the scheduler's own documentation"
key: {key}
value_schema: {{type: string}}  # string, integer, number or boolean; enum, minimum, maximum
flag: ["--a-flag", "{{value}}"]  # for a boolean, the flag alone: added when true
example: "a value to test with"
""",
}


def start(ctx: Context, kind: str, name: str | None) -> tuple[Path, bool]:
    """Make the work folder with a skeleton to fill in; returns (folder, made now)."""
    if kind not in SKELETONS:
        raise ActionRefused(
            f"there is no addition kind {kind!r}", fix=f"choose one of: {', '.join(SKELETONS)}"
        )
    if not name or not re.match(NAME, name):
        raise ActionRefused(
            "an addition needs a --name: lower case letters, digits and dashes, starting with "
            "a letter",
            fix=f"for example: hpcnav adapt start --kind {kind} --name my-{kind.split('_')[0]}",
        )
    folder = adapt.work_dir(ctx.site.site, name)
    path = folder / "addition.yaml"
    if path.exists():
        return folder, False
    if (folder / "recordings").exists():
        raise ActionRefused(f"{name} is already the name of a dialect adaptation")
    folder.mkdir(parents=True, exist_ok=True)
    today = ctx.now().date().isoformat()
    path.write_text(
        SKELETONS[kind].format(name=name, today=today, key=name.replace("-", "_")),
        encoding="utf-8",
    )
    (folder / "TASK.md").write_text(_task(ctx, kind, name), encoding="utf-8")
    return folder, True


def _task(ctx: Context, kind: str, name: str) -> str:
    return "\n".join(
        [
            f"# Add a {KIND_WORDS[kind]} to HPC Navigator for {ctx.site.display_name}: {name}",
            "",
            "1. Fill in `addition.yaml` (data only; the schema is "
            "`schema/addition/v1/addition.schema.json` in HPC Navigator). Say where each fact "
            "comes from.",
            "2. Run `hpcnav adapt test --name " + name + ' --reason "..."`. Fix what fails.',
            "3. When it passes, run `hpcnav adapt apply --name " + name + ' --reason "..."` and '
            "show the researcher the summary. Only if they say yes, run the `hpcnav approve` "
            "command it prints: it asks for their fingerprint or password.",
            "",
            "Approvals, limits, transfer roots and blocked commands can't be changed this way. "
            "Undo at any time: `hpcnav adapt undo " + name + "`.",
            "",
            *(HOWTO_TASK if kind == "howto" else []),
        ]
    )


HOWTO_TASK = [
    "## Writing the page",
    "",
    "- Write what the researcher asked you to keep, in their words where they gave them, as the "
    "shipped pages are written: short, plain, with how you know each thing (observed today, "
    "the researcher said so, a manual's URL).",
    "- `when` is the situations in which you should read it, not a summary.",
    "- To correct a shipped page, use its id (`hpcnav agent-files` lists the pages); your "
    "version is used instead until undone.",
    "- Act through hpcnav in every recipe (submit, stop, move). Never an acting scheduler "
    "command and never `hpcnav approve`: the test refuses both.",
    "- Once applied, the agent files are installed again, and the page is read from your next "
    "session on.",
    "",
]


# Testing


def _own_flags(adapter: SchedulerAdapter) -> set[str]:
    """Flags the adapter sets itself or its released dialects use."""
    from hpcnav.dialects import DialectAdapter, load_dialects

    flags = set(getattr(adapter, "reserved_flags", ()))
    if isinstance(adapter, DialectAdapter):
        for d in load_dialects(adapter.dialect_folder):
            for argv in d.commands.values():
                flags |= {t.split("=", 1)[0] for t in argv if t.startswith("-")}
    return flags


def _own_keys(adapter: SchedulerAdapter) -> set[str]:
    path = getattr(adapter, "extension_schema", None)
    if path is None:
        return set()
    import json

    return set(json.loads(Path(path).read_text(encoding="utf-8")).get("properties", {}))


def test(
    ctx: Context, folder: Path, reason: str, *, live: bool, check: Any, submit_and_stop: Any
) -> dict[str, Any]:
    """Every check for one addition: the report ``test.json`` keeps."""
    path = folder / "addition.yaml"
    checks: list[dict[str, Any]] = []
    changes: list[str] = []
    untested: list[str] = []
    addition = None
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except YAMLError as exc:
        data = None
        checks.append(check("the addition is a YAML file", False, str(exc)[:300]))
    if data is not None:
        refused = file_refusals(data)
        checks.append(
            check("leaves the protected safety core alone", not refused, "; ".join(refused))
        )
        if not refused:
            try:
                addition = parse(data)
            except AdditionError as exc:
                checks.append(check("fits the addition schema", False, str(exc)))
            else:
                checks.append(check("fits the addition schema", True))
    acting_tested = False
    if addition is not None:
        if addition.name != folder.name:
            checks.append(
                check("its name is its folder's", False, f"name it {folder.name}, or move it")
            )
        adapter = ctx.adapter
        refused = addition_refusals(
            addition, site=ctx.site, own_keys=_own_keys(adapter), own_flags=_own_flags(adapter)
        )
        checks.append(
            check("stays within what an addition may change", not refused, "; ".join(refused))
        )
        if not refused:
            kind_checks, changes, untested = KIND_TESTS[addition.kind](ctx, addition, check)
            checks += kind_checks
            if (
                addition.kind == "extension_key"
                and all(c["ok"] for c in checks)
                and _can_try_live(ctx, live, untested)
            ):
                real = ctx.open_adapter(ctx.site)
                real.added_keys = {**getattr(real, "added_keys", {}), addition.key: addition}  # type: ignore[attr-defined]
                spec = _with_key(ctx, addition)
                try:
                    result = submit_and_stop(ctx, real, reason, spec)
                except (ActionRefused, AdapterError, NotSupported) as exc:
                    result = check(
                        "submit and stop one CPU-only job with it",
                        False,
                        f"{exc}; if an adapt-check job is still running, stop it",
                    )
                result["name"] = "submit and stop one CPU-only job with it"
                checks.append(result)
                acting_tested = result["ok"]
    passed = bool(checks) and all(c["ok"] for c in checks)
    kind = addition.kind if addition is not None else "addition"
    what = "; ".join(changes) if changes else "nothing readable yet"
    failed = [c for c in checks if not c["ok"]]
    result_words = (
        f"all {len(checks)} checks pass"
        if not failed
        else f"{len(failed)} of {len(checks)} checks fail ("
        + "; ".join(f"{c['name']}: {c['detail'][:120]}" for c in failed)
        + ")"
    )
    summary = (
        f"{KIND_WORDS.get(kind, 'Addition').capitalize()} {folder.name} for "
        f"{ctx.site.display_name}: {what}"
        + (f"; untested: {'; '.join(untested)}" if untested else "")
        + f"; {result_words}"
    )
    return {
        "name": folder.name,
        "kind": kind,
        "sha256": adapt.sha256(path),
        "tested_at": ctx.now().isoformat(timespec="seconds"),
        "passed": passed,
        "acting_tested": acting_tested,
        "released": None,
        "changes": changes,
        "checks": checks,
        "untested": untested,
        "summary": summary,
    }


def _can_try_live(ctx: Context, live: bool, untested: list[str]) -> bool:
    if not live:
        untested.append("whether the scheduler takes the flag (skipped: --no-live)")
        return False
    if not ctx.site.scheduler.free_cpu_jobs:
        untested.append(
            f"whether the scheduler takes the flag: CPU-only jobs aren't free at "
            f"{ctx.site.display_name}"
        )
        return False
    return True


def _with_key(ctx: Context, addition: Any) -> Any:
    from hpcnav.actions.adapt import _test_spec

    spec = _test_spec()
    family = ctx.site.scheduler.type
    block = {**spec.extensions.get(family, {}), addition.key: addition.example}
    return spec.model_copy(update={"extensions": {**spec.extensions, family: block}})


def _known_error(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    rx = re.compile(a.entry.pattern)
    missed = [ex for ex in a.examples if not rx.search(ex)]
    broad = [ln or "an empty line" for ln in BENIGN_LINES if rx.search(ln)]
    checks = [
        check(
            "the pattern explains every example",
            not missed,
            "; ".join(f"doesn't match {m!r}" for m in missed),
        ),
        check(
            "the pattern leaves ordinary lines alone",
            not broad,
            "; ".join(f"matches {b!r}" for b in broad),
        ),
    ]
    released = {e.id for e in site_pack(ctx.site.site).errors}
    replaces = " (replaces the released entry)" if a.entry.id in released else ""
    untested = (
        []
        if a.entry.source.drives_behaviour
        else ["its source is inferred, so it stays hidden until a person confirms it"]
    )
    cause = a.entry.cause.rstrip(".")
    cause = cause[:1].lower() + cause[1:] if cause[1:2].islower() else cause
    return checks, [f"explains when {cause}{replaces}"], untested


def _fact(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    released = {f.id for f in site_pack(ctx.site.site).facts}
    replaces = " (replaces the released fact)" if a.entry.id in released else ""
    return [], [f"says {a.entry.statement[:120]!r}{replaces}"], []


def _template(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    try:
        spec = parse_spec(a.spec)
        checked = check_spec(spec, ctx.site, ctx.adapter)
        ctx.adapter.submit(spec, dry_run=True)
    except (SpecRefused, NotSupported, AdapterError) as exc:
        return [check("the job spec would be accepted (a dry run)", False, str(exc))], [], []
    need = needs_approval(checked.gpu, checked.gpu_hours, ctx.site.approvals)
    replaces = (
        " (replaces the released one)" if (templates_dir() / f"{a.name}.yaml").is_file() else ""
    )
    words_ = f"starts {spec.name}, {checked.gpu:g} GPUs for about {spec.expected_hours:g} h"
    if need:
        words_ += "; submitting it waits for your approval"
    return [check("the job spec would be accepted (a dry run)", True)], [words_ + replaces], []


def _gpu_preset(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    problem = ""
    if a.gpu < 1 and not ctx.adapter.capabilities.supports_fractions:
        problem = f"{ctx.site.display_name} takes whole GPUs only"
    elif a.gpu >= 1 and a.gpu != int(a.gpu):
        problem = "ask for whole GPUs, or for a fraction of one"
    old = ctx.site.gpu_presets.get(a.preset)
    change = f"gpu: {a.preset} means {a.gpu:g} GPU" + (f" (was {old:g})" if old else "")
    return [check("the cluster can give that amount", not problem, problem)], [change], []


def _transfer(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    t = ctx.site.transfer
    changes = []
    for name, settings in a.remotes.items():
        for field, value in settings.model_dump(exclude_none=True).items():
            before = getattr(t.remotes[name], field)
            if before != value:
                changes.append(f"remote {name} {field}: {before or 'not set'} -> {value}")
    if a.workspace and a.workspace != t.workspace:
        changes.append(f"transfer workspace: {t.workspace or 'not set'} -> {a.workspace}")
    for name, cid in a.globus_collections.items():
        changes.append(f"Globus collection for {name}: {cid}")
    merged = t.model_dump()
    try:
        for name, settings in a.remotes.items():
            merged["remotes"][name].update(settings.model_dump(exclude_none=True))
        Transfer.model_validate(merged)
    except Exception as exc:
        return [check("the settings fit the site config", False, str(exc)[:200])], changes, []
    return (
        [check("the settings fit the site config", bool(changes), "they change nothing")],
        (changes),
        [],
    )


def _extension_key(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    checks = []
    try:
        Draft202012Validator.check_schema(a.value_schema)
        errors = [e.message for e in Draft202012Validator(a.value_schema).iter_errors(a.example)]
    except SchemaError as exc:
        errors = [f"value_schema: {exc.message}"]
    checks.append(check("the example fits value_schema", not errors, "; ".join(errors)))
    family = ctx.site.scheduler.type
    rendered = [p.replace("{value}", str(a.example)) for p in a.flag]
    if isinstance(a.example, bool):
        rendered = [p for p in a.flag if "{value}" not in p] if a.example else []
    if not errors:
        adapter = ctx.open_adapter(ctx.site)
        adapter.added_keys = {**getattr(adapter, "added_keys", {}), a.key: a}  # type: ignore[attr-defined]
        try:
            command = adapter.submit(_with_key(ctx, a), dry_run=True)
            ok = all(r in command for r in rendered)
            detail = f"adds {' '.join(rendered)}" if ok else f"the command lacks {rendered}"
        except (SpecRefused, NotSupported, AdapterError) as exc:
            ok, detail = False, str(exc)
        checks.append(check("a dry run puts the flag in the submit command", ok, detail))
    change = f"extensions.{family}.{a.key} becomes {' '.join(a.flag)}"
    if words(a.flag) & {"priority", "preemptible", "preemptibility"}:
        change += " (it may change when or how the job runs)"
    return checks, [change], []


def _howto(ctx: Context, a: Any, check: Any) -> tuple[list[Any], list[str], list[str]]:
    from hpcnav import agentfiles, domains
    from hpcnav.cli import cli

    known = {name for name, _ in agentfiles.command_table(cli)}
    named = re.findall(r"`(hpcnav [a-z-]+(?: [a-z-]+)?)", a.page.text)
    unknown = sorted(
        {c for c in named if c not in known and not any(k.startswith(c + " ") for k in known)}
    )
    checks = [check("it names only hpcnav commands that exist", not unknown, ", ".join(unknown))]
    on, _ = domains.enabled()
    shipped = {p.id: p for p in agentfiles.pages(site_pack(ctx.site.site), on)}
    old = shipped.get(a.page.id)
    if old is not None and old.layer != "yours":
        change = (
            f"the agent reads your version of the page {old.title!r} instead of the released one"
        )
    else:
        change = f"the agent gets the page {a.page.title!r}, to read when {a.page.when}"
    return checks, [change], []


KIND_TESTS = {
    "known_error": _known_error,
    "fact": _fact,
    "template": _template,
    "gpu_preset": _gpu_preset,
    "transfer": _transfer,
    "extension_key": _extension_key,
    "howto": _howto,
}


# Installing, after approval


def carry_out(ctx: Context, stored: dict[str, Any], folder: Path) -> tuple[str, Path]:
    """Check once more and install the addition; returns (its kind, the installed file)."""
    path = folder / "addition.yaml"
    data = load_yaml(path.read_text(encoding="utf-8"))
    refused = file_refusals(data)
    addition = parse(data)
    refused += addition_refusals(
        addition,
        site=ctx.site,
        own_keys=_own_keys(ctx.adapter),
        own_flags=_own_flags(ctx.adapter),
    )
    if refused:
        raise ActionRefused("; ".join(refused))
    target = adapt.install(
        ctx.site.site,
        addition.name,
        path.read_text(encoding="utf-8"),
        {
            "applied_at": ctx.now().isoformat(timespec="seconds"),
            "sha256": stored["sha256"],
            "acting_tested": stored.get("acting_tested", False),
            "from": None,
            "summary": stored.get("summary"),
        },
        kind=addition.kind,
    )
    return addition.kind, target


def share_files(site: str, folder: Path, tree: Path) -> list[str]:
    """Write a tested addition into a checkout where it belongs; returns the paths written."""
    data = load_yaml((folder / "addition.yaml").read_text(encoding="utf-8"))
    a = parse(data)
    if a.kind == "transfer":
        raise ActionRefused(
            "transfer settings hold your own hosts and user names, which shared site files "
            "never carry; they stay local"
        )
    if a.kind in ("known_error", "fact"):
        rel = f"sites/{site}/pack/{'errors' if a.kind == 'known_error' else 'facts'}.yaml"
        from hpcnav.yamlio import dump_yaml

        entry = dump_yaml([a.entry.model_dump(mode="json", exclude_none=True)])
        with (tree / rel).open("a", encoding="utf-8") as fh:
            fh.write(f"# Added with hpcnav adapt: {a.about}\n{entry}")
        return [rel]
    if a.kind == "template":
        from hpcnav.yamlio import dump_yaml

        rel = f"templates/jobs/{a.name}.yaml"
        (tree / rel).write_text(f"# {a.about}\n" + dump_yaml(a.spec), encoding="utf-8")
        return [rel]
    rel = f"sites/{site}/proposed/{a.name}.yaml"  # a preset or a job setting: folded in by hand
    (tree / rel).parent.mkdir(parents=True, exist_ok=True)
    (tree / rel).write_text((folder / "addition.yaml").read_text(encoding="utf-8"))
    return [rel]
