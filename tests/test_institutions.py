"""Institution pages: what a university offers, readable before any site is set up."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from hpcnav import institutions as inst
from hpcnav.cli import cli as main
from hpcnav.resources import institutions_dir
from hpcnav.site import SiteError, resolve_sites

from tests.conftest import REPO

PAGE = """---
institution: example
name: Example University
updated: 2026-10-01
facilities:
  - id: gpu
    name: Example GPU
    kind: gpu
    about: A cluster.
    eligible: Staff.
    access: Ask the helpdesk.
    site: apollo
    source: {tag: docs, url: "https://example.edu/gpu"}
contacts:
  - {id: help, name: Helpdesk, about: faults, url: "https://example.edu/help",
     source: {tag: docs, url: "https://example.edu/help"}}
---
# Example

Body text.
"""


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, list(args))
    return result.exit_code, result.output


def put(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text)
    return path


# the pages that ship


def test_every_bundled_page_loads_and_names_real_sites() -> None:
    pages = [p for p in inst.listed() if p.origin == "bundled"]
    assert "usyd" in [p.id for p in pages]
    sites = inst.known_sites()
    for p in pages:
        assert p.error is None and p.institution is not None, p.error
        page = p.institution
        assert page.institution == p.id and page.facilities and page.contacts
        for f in page.facilities:
            assert f.site is None or f.site in sites, f"{p.id}/{f.id} names no known site"


def test_the_sydney_page_says_where_each_fact_came_from_and_guesses_nothing() -> None:
    loaded = inst.load("usyd")
    assert loaded is not None and loaded.institution is not None
    page = loaded.institution
    assert [f.id for f in page.facilities] == ["apollo", "rds"]
    assert not page.unconfirmed()
    apollo = page.facilities[0]
    assert apollo.site == "apollo" and apollo.kind == "gpu" and "DashR" in (apollo.access or "")


# the format


def test_a_page_parses_with_its_text() -> None:
    page = inst.parse(PAGE)
    assert page.name == "Example University" and page.updated == dt.date(2026, 10, 1)
    assert page.facilities[0].kind == "gpu" and page.text.startswith("# Example")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("# no front matter\n", "must start with"),
        ("---\nname: x\n", "no closing"),
        ("---\n- a list\n---\n", "must be a YAML mapping"),
        (PAGE.replace("kind: gpu", "kind: quantum"), "kind"),
        (PAGE.replace("name: Example University\n", ""), "name"),
        (PAGE.replace("updated: 2026-10-01", "updated: last week"), "updated"),
        (PAGE.replace("institution: example", "institution: Example Uni"), "institution"),
        (PAGE.replace("    kind: gpu", "    kind: gpu\n    price: free"), "price"),
        (PAGE.replace("{id: help,", "{id: gpu,"), "used twice"),
        (
            PAGE.replace(
                'source: {tag: docs, url: "https://example.edu/gpu"}', "source: {tag: docs}"
            ),
            "url",
        ),
    ],
)
def test_a_page_with_a_mistake_is_refused(text: str, message: str) -> None:
    with pytest.raises(inst.InstitutionError, match=message):
        inst.parse(text)


def test_a_page_nobody_has_checked_for_a_year_says_so() -> None:
    page = inst.parse(PAGE)
    assert not page.stale(dt.date(2027, 9, 30)) and page.stale(dt.date(2027, 10, 2))


def test_a_guess_is_listed_as_unconfirmed() -> None:
    page = inst.parse(
        PAGE.replace(
            'source: {tag: docs, url: "https://example.edu/gpu"}', "source: {tag: inferred}"
        )
    )
    assert [e.id for e in page.unconfirmed()] == ["gpu"]


# local pages


def test_a_local_page_is_found_and_a_bundled_one_wins(hpcnav_home: Path) -> None:
    put(inst.local_dir(), "example.md", PAGE)
    put(inst.local_dir(), "usyd.md", PAGE.replace("institution: example", "institution: usyd"))
    by_id = {p.id: p for p in inst.listed()}
    assert by_id["example"].origin == "local" and by_id["example"].error is None
    assert by_id["usyd"].origin == "bundled" and (hpcnav_home / "institutions" / "usyd.md").exists()
    assert (
        by_id["usyd"].institution is not None
        and by_id["usyd"].institution.name != "Example University"
    )


def test_a_broken_local_page_is_reported_and_hides_nothing(hpcnav_home: Path) -> None:
    put(inst.local_dir(), "broken.md", "---\nname: x\n")
    put(inst.local_dir(), "example.md", PAGE)
    put(inst.local_dir(), "wrongname.md", PAGE)
    put(inst.local_dir(), "README.md", "# not a page\n")
    put(inst.local_dir(), "_draft.md", PAGE)
    by_id = {p.id: p for p in inst.listed()}
    assert by_id["broken"].error and by_id["example"].error is None
    assert "must be named example.md" in (by_id["wrongname"].error or "")
    assert "README" not in by_id and "_draft" not in by_id and "usyd" in by_id


# the command


def test_institutions_lists_without_any_site_configured() -> None:
    code, out = run("institutions")
    assert code == 0 and "usyd" in out and "University of Sydney" in out
    code, out = run("institutions", "--json")
    rows = json.loads(out)["data"]
    assert code == 0 and rows[0]["institution"] == "usyd" and rows[0]["facilities"] == 2


def test_institutions_shows_a_page_and_the_next_step() -> None:
    code, out = run("institutions", "usyd")
    assert code == 0 and "Apollo (gpu)" in out and "How to get in:" in out
    assert "hpcnav site add apollo" in out and "Source: docs, https://" in out
    assert "Contacts:" in out and "Sydney Informatics Hub" in out


def test_the_next_step_changes_once_the_site_is_added() -> None:
    assert run("site", "add", "apollo")[0] == 0
    _, out = run("institutions", "usyd")
    assert "In HPC Navigator: hpcnav access --site apollo" in out
    assert "In HPC Navigator: hpcnav site add apollo" not in out


def test_institutions_json_says_what_is_confirmed_and_what_is_set_up() -> None:
    code, out = run("institutions", "usyd", "--json")
    data = json.loads(out)["data"]
    assert code == 0 and data["institution"] == "usyd" and data["stale"] is False
    apollo, rds = data["facilities"]
    assert apollo["site_state"] == "available" and apollo["confirmed"] is True
    assert rds["site_state"] is None and data["contacts"][0]["id"] == "sih"


def test_an_unknown_institution_names_the_known_ones() -> None:
    code, out = run("institutions", "nowhere", "--json")
    data = json.loads(out)
    assert code == 2 and "available: usyd" in data["errors"][0]
    assert any("institutions/README.md" in e for e in data["errors"])


def test_a_stale_or_guessed_page_still_shows_with_a_warning(hpcnav_home: Path) -> None:
    old = PAGE.replace("2026-10-01", "2020-01-01").replace(
        'source: {tag: docs, url: "https://example.edu/gpu"}', "source: {tag: inferred}"
    )
    put(inst.local_dir(), "example.md", old)
    code, out = run("institutions", "example")
    assert code == 1 and "not been reviewed for over" in out and "[unconfirmed: a guess]" in out
    assert "no site called" not in out  # the site it names (apollo) is real
    code, out = run("institutions")
    assert code == 1 and "may be out of date" in out


def test_a_facility_naming_a_site_that_is_not_installed_says_so(hpcnav_home: Path) -> None:
    put(inst.local_dir(), "example.md", PAGE.replace("site: apollo", "site: nowhere"))
    code, out = run("institutions", "example")
    assert code == 0 and "no site called nowhere is installed here" in out


def test_a_broken_page_is_an_error(hpcnav_home: Path) -> None:
    put(inst.local_dir(), "broken.md", "---\nname: x\n")
    code, out = run("institutions")
    assert code == 2 and "usyd" in out and "not readable" in out
    code, out = run("institutions", "broken")
    assert code == 2 and "no closing" in out


# where a newcomer is pointed to it


def test_the_no_site_messages_point_to_setup_which_starts_from_it() -> None:
    with pytest.raises(SiteError, match=r"hpcnav setup \(it asks which institution"):
        resolve_sites(None)
    with pytest.raises(SiteError, match="never answering one itself"):
        resolve_sites(None)
    code, out = run("site", "list")
    assert code == 0 and "hpcnav setup" in out and "hpcnav institutions" in out


def test_the_pages_folder_is_the_repository_one() -> None:
    assert institutions_dir() == REPO / "institutions"
    assert (REPO / "institutions" / "README.md").is_file()
