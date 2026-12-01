"""How-to pages (2026-11-06): one Markdown format for four layers of agent know-how."""

from __future__ import annotations

from pathlib import Path

import pytest
from hpcnav import howto
from hpcnav.howto import HowToError, load_dir, merge, parse_page

from tests.conftest import REPO

PAGE = """---
id: venvs
title: Environments
when: setting up packages
source: {tag: docs, url: "https://example.org/guide"}
---
Make the environment in a free CPU job.
"""


def test_a_page_is_front_matter_and_markdown() -> None:
    p = parse_page(PAGE, "venvs.md", "site")
    assert (p.id, p.title, p.when, p.layer, p.confirmed) == (
        "venvs",
        "Environments",
        "setting up packages",
        "site",
        True,
    )
    assert p.path == "howto/venvs.md"
    assert "Source: docs: https://example.org/guide." in p.rendered()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.replace("when: setting up packages\n", ""), "when"),
        (
            lambda t: t.replace('{tag: docs, url: "https://example.org/guide"}', "{tag: docs}"),
            "url",
        ),
        (lambda t: t.replace("id: venvs", "id: Venvs!"), "id"),
        (lambda t: t.split("---\n", 2)[2], "front matter"),
        (lambda t: t.replace("\n---\nMake", "\nMake"), "closing"),
    ],
)
def test_a_page_without_what_it_needs_is_refused(change: object, message: str) -> None:
    with pytest.raises(HowToError, match=message):
        parse_page(change(PAGE), "venvs.md", "site")  # type: ignore[operator]


def test_a_pages_id_matches_its_file_name(tmp_path: Path) -> None:
    (tmp_path / "other.md").write_text(PAGE)
    with pytest.raises(HowToError, match="must match the file name"):
        load_dir(tmp_path, "site")
    assert load_dir(tmp_path / "missing", "site") == []


def test_a_later_layer_replaces_a_page_with_the_same_id() -> None:
    general = parse_page(PAGE, "a", "general")
    yours = parse_page(PAGE.replace("Environments", "Our environments"), "b", "yours")
    other = parse_page(PAGE.replace("id: venvs", "id: other"), "c", "site")
    merged = merge([general, other], [yours])
    assert [p.id for p in merged] == ["venvs", "other"]
    assert merged[0].title == "Our environments" and merged[0].replaced == "general"
    assert "(your version)" in merged[0].rendered()


def test_an_inferred_page_is_not_confirmed() -> None:
    p = parse_page(
        PAGE.replace('{tag: docs, url: "https://example.org/guide"}', "{tag: inferred}"),
        "x",
        "site",
    )
    assert not p.confirmed


def test_general_pages_name_no_scheduler_or_site() -> None:
    """The general layer is for any cluster: the site's and the scheduler's words go in the
    site pack."""
    words = ("runai", "run:ai", "apollo", "slurm", "pbs", "dashr", "pvc")
    for page in howto.load_dir(REPO / "agent-guide" / "howto", "general"):
        text = page.text.lower()
        assert not [w for w in words if w in text], page.id


def test_shipped_pages_load() -> None:
    from hpcnav.site.pack import load_pack

    load_pack(REPO / "sites" / "apollo" / "pack")
    howto.load_dir(REPO / "agent-guide" / "howto", "general")
