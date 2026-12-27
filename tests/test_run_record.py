"""Tests for turning a plan into a record (DESIGN.md §11.1, design-v1.md 9).

Three of these exist because running the layer over the fleet found what the
tests written beside it did not: a summary line that ran to forty wrapped
lines, URLs broken in half by the wrapper, and `recipe-kept` printed for a line
that is emphatically not recipe-owned.
"""

from __future__ import annotations

import pytest

from swage.config import ConfigTree, load_config
from swage.mapping import NameResolver, StaticPackageIndex
from swage.plan import (
    Decision,
    DroppedFloor,
    Finding,
    PythonMin,
    plan_recipe,
)
from swage.recipe import Recipe, read_recipe
from swage.run import record, render_summary, was_shortened
from swage.run.record import _reason
from swage.upstream import RecipeUpstream, parse_pyproject

from .conftest import WriteTree, plan_of

PYTHON_MIN = PythonMin("3.10", ".ci_support/linux_64_.yaml")

RECIPE = """\
build:
  noarch: python
requirements:
  host:
    - python ${{ python_min }}.*
    - pip
  run:
    - python >=${{ python_min }}
    - requests >=2.0
    - leftover >=1.0
"""

UPSTREAM = parse_pyproject(
    '[project]\nname = "demo"\nversion = "2.0"\n'
    'dependencies = ["requests >=2.31"]\n'
    '[project.optional-dependencies]\nasync = ["greenlet >=3"]\n'
    '[build-system]\nrequires = ["setuptools"]\n'
)


def _tree(write_tree: WriteTree) -> ConfigTree:
    return load_config(
        write_tree(
            {"defaults.yaml": "trust: never\nrecipe_owned:\n  names: [python, pip]\n"}
        )
    )


def _record(write_tree: WriteTree, outcome: str = "needs-review"):  # type: ignore[no-untyped-def]
    tree = _tree(write_tree)
    config = tree.for_feedstock("demo")
    recipe = read_recipe(RECIPE)
    resolver = NameResolver(
        config.name_map,
        StaticPackageIndex(frozenset({"requests", "leftover", "setuptools"})),
    )
    plan = plan_recipe(
        recipe, RecipeUpstream.of(UPSTREAM), config, resolver, PYTHON_MIN
    )
    return record("demo", outcome, plan=plan)  # type: ignore[arg-type]


def _lines(record) -> dict[str, tuple[str, str, str]]:  # type: ignore[no-untyped-def]
    return {
        line.text.split()[0]: (line.action, line.origin, line.source)
        for section in record.sections
        for line in section.lines
    }


def test_a_line_upstream_still_declares_is_a_bump_showing_both_values(
    write_tree: WriteTree,
) -> None:
    """A bump nobody can see the old value of is a bump nobody can check."""
    lines = _lines(_record(write_tree))
    action, origin, _ = lines["requests"]
    assert action == "bump"
    assert "requests >=2.0 -> >=2.31" in {
        line.text for section in _record(write_tree).sections for line in section.lines
    }
    assert origin == "upstream-core"


def test_a_line_the_recipe_already_has_unchanged_is_a_keep(
    write_tree: WriteTree,
) -> None:
    assert _lines(_record(write_tree))["pip"][0] == "keep"


def test_an_unattributable_line_is_not_reported_as_recipe_kept(
    write_tree: WriteTree,
) -> None:
    """`recipe-kept` is an allowlist, never a fallback (design-v1.md 3.3.6).

    The planner carries it as a placeholder on a line it kept but could not
    explain. Printing it would be false in the one place it matters most:
    someone running `explain` to find out why G1 failed.
    """
    action, origin, source = _lines(_record(write_tree))["leftover"]
    assert action == "keep"
    assert origin == "unexplained"
    assert source == "not in this upstream release"


def test_a_recipe_owned_line_still_says_recipe_kept(write_tree: WriteTree) -> None:
    """The allowlist half of the same rule has to keep working."""
    assert _lines(_record(write_tree))["python"][1] == "recipe-kept"


def test_a_line_under_upstreams_own_name_is_not_called_never_upstream(
    write_tree: WriteTree,
) -> None:
    """Upstream declares it; conda-forge publishes what it means as something else.

    This column holds one short phrase, so a fall-through would print a false
    statement about the line rather than a vaguer one (design-v1.md 3.2.2).
    """
    root = write_tree(
        {
            "defaults.yaml": "trust: never\nrecipe_owned:\n  names: [python, pip]\n",
            "name-map.yaml": "psycopg2-binary: psycopg2\n",
        }
    )
    config = load_config(root).for_feedstock("demo")
    recipe = read_recipe(
        "build:\n  noarch: python\n"
        "requirements:\n  run:\n"
        "    - python >=${{ python_min }}\n"
        "    - psycopg2-binary >=2.9\n"
    )
    upstream = parse_pyproject(
        '[project]\nname = "demo"\nversion = "2.0"\n'
        'dependencies = ["psycopg2-binary >=2.9"]\n'
    )
    plan = plan_recipe(
        recipe,
        RecipeUpstream.of(upstream),
        config,
        NameResolver(
            config.name_map, StaticPackageIndex.of("psycopg2", "psycopg2-binary")
        ),
        PYTHON_MIN,
    )
    made = record("demo", "needs-review", plan=plan)

    assert _lines(made)["psycopg2-binary"][2] == "renamed on conda-forge"


def test_a_finding_is_summarized_as_its_check_and_its_subject(
    write_tree: WriteTree,
) -> None:
    """The one line beside a feedstock's name is twelve words (DESIGN.md §3.2).

    A real feedstock fails the accounting check on eighteen lines, and one
    finding's sentence alone runs to three wrapped lines of terminal. The line
    names the check's sentence and what the first finding is about, and
    counts the rest; `explain` holds the sentences.
    """
    made = _record(write_tree)
    # The identifier is not in the line: `G1: ...` reads as though the
    # interesting half were the `G1`, and means nothing without the design.
    assert not made.reason.startswith("G1")
    assert made.reason == "a requirement is not accounted for: `leftover >=1.0`"
    assert not was_shortened(made.reason)


def test_the_rest_of_the_findings_are_counted_not_printed() -> None:
    """`airflow` and `mpas_tools` both count exactly one in the fleet audit."""
    one = Finding("unaccounted", "one", "", "`one` is unaccounted for")
    two = Finding("recheck", "two !=2", "", "`two !=2` is temporary")
    three = Finding("recheck", "three !=3", "", "`three !=3` is temporary")

    single = _reason("demo", "needs-review", (one, two), "", "")
    assert single == "a requirement is not accounted for: `one` (+1 more finding)"
    assert was_shortened(single)
    several = _reason("demo", "needs-review", (one, two, three), "", "")
    assert several.endswith("(+2 more findings)")
    assert was_shortened(several)


def test_a_floor_removal_is_summarized_as_its_own_sentence() -> None:
    """`python_min` is no requirement, and the subject alone does not say why
    it goes (DESIGN.md §16).
    """
    said = DroppedFloor("3.11", "3.11").said
    finding = Finding("floor-removal", "python_min: 3.11", "", said)
    assert _reason("linopy", "needs-review", (finding,), "", "") == (
        "would remove `python_min: 3.11` from `context`: conda-forge's own "
        "floor is also 3.11"
    )


def test_a_stop_that_names_the_feedstock_loses_the_name_beside_its_column() -> None:
    """Most `ForgeError`s open with the feedstock, for a terminal with no column."""
    made = record(
        "airflow", "failed", stopped="airflow: the recipe builds from 4 sources"
    )
    assert made.reason == "the recipe builds from 4 sources"


@pytest.mark.parametrize(
    "detail",
    [
        "https://github.com/OpenLineage/OpenLineage/archive/refs/tags/1.40.1.tar.gz",
        "apache-airflow-providers-microsoft-azure is in the recipe",
    ],
)
def test_a_url_or_a_package_name_is_never_broken_in_half(detail: str) -> None:
    """A URL split across two lines is a URL nobody can copy."""
    from swage.run import Record, Run

    run = Run(feedstocks=(Record(feedstock="demo", outcome="failed", reason=detail),))
    rendered = render_summary(run, width=60, color=False)
    token = detail.split()[0]
    assert token in rendered


def test_a_stopped_feedstock_summarizes_on_its_first_line() -> None:
    made = record(
        "markupsafe",
        "failed",
        stopped=(
            "`markupsafe` chooses whether it is noarch rather than stating it"
            "\n  and more detail"
        ),
    )
    assert made.reason == (
        "`markupsafe` chooses whether it is noarch rather than stating it"
    )
    assert made.sections == ()


def test_an_unaccounted_extra_becomes_a_note_not_a_detail() -> None:
    """design-v1.md 4: reported and not gated, so it must not read as a verdict."""
    made = record(
        "demo",
        "automerge",
        plan=plan_of(
            unaccounted_extras=("tracing",),
            upstream=RecipeUpstream.of(
                parse_pyproject('[project]\nname = "demo"\nversion = "2.19.0"\n')
            ),
        ),
    )
    assert made.reason == ""
    assert made.notes == (
        "upstream 2.19.0 declares extra 'tracing', which no output draws on",
    )


def test_a_plan_with_everything_accounted_for_carries_no_notes() -> None:
    made = record("demo", "automerge", plan=plan_of())
    assert made.notes == ()


BUILD_PINNED_RECIPE = """\
requirements:
  host:
    - python ${{ python_min }}.*
    - pip
    - hdf5
    - hdf5 * nompi_*
  run:
    - python >=${{ python_min }}
    - requests >=2.0
"""


def test_a_plain_line_is_not_reported_as_a_bump_of_the_build_pinned_one(
    write_tree: WriteTree,
) -> None:
    """Both are kept, and a report saying otherwise describes an edit nobody made.

    `esmf` states `hdf5` and `hdf5 * ${{ mpi_prefix }}_*` in one section on
    purpose. Filed under the package name alone, the section had one "before"
    for the two of them -- the last one read -- so the plain line came out as
    `hdf5 * nompi_* -> hdf5`.
    """
    tree = _tree(write_tree)
    config = tree.for_feedstock("demo")
    recipe = read_recipe(BUILD_PINNED_RECIPE)
    resolver = NameResolver(
        config.name_map,
        StaticPackageIndex(frozenset({"requests", "hdf5", "setuptools"})),
    )
    plan = plan_recipe(
        recipe, RecipeUpstream.of(UPSTREAM), config, resolver, PYTHON_MIN
    )
    made = record("demo", "needs-review", plan=plan)

    host = next(s for s in made.sections if s.section == "host")
    assert [(line.action, line.text) for line in host.lines if "hdf5" in line.text] == [
        ("keep", "hdf5"),
        ("keep", "hdf5 * nompi_*"),
    ]


FOLDED_RECIPE = RECIPE.replace(
    "    - pip\n",
    "    - pip\n"
    '    - if: mpi != "nompi"\n'
    "      then:\n"
    "        - hdf5\n"
    "        - hdf5 * mpi_*\n",
)


def test_one_condition_stating_a_package_twice_is_a_keep(
    write_tree: WriteTree,
) -> None:
    """`parallelio` states `libpnetcdf` and its mpi build under one condition.

    Filed one line per dependency under the package name, the second line
    replaced the first, and the entry came out as a bump of itself.
    """
    tree = _tree(write_tree)
    config = tree.for_feedstock("demo")
    resolver = NameResolver(
        config.name_map,
        StaticPackageIndex(frozenset({"requests", "hdf5", "setuptools"})),
    )
    plan = plan_recipe(
        read_recipe(FOLDED_RECIPE),
        RecipeUpstream.of(UPSTREAM),
        config,
        resolver,
        PYTHON_MIN,
    )
    made = record("demo", "needs-review", plan=plan)

    host = next(s for s in made.sections if s.section == "host")
    assert [(line.action, line.text) for line in host.lines if "hdf5" in line.text] == [
        ("keep", 'if: mpi != "nompi" then: hdf5, hdf5 * mpi_*'),
    ]


REMOVAL = Finding("removal", "google-api-core", "", "would remove `google-api-core`")


def test_a_feedstock_that_would_be_pushed_says_how_much_would_change() -> None:
    """Every feedstock in the bucket is there for the same reason.

    That reason is the bucket's own heading, so repeating it per feedstock
    printed "not approved for automatic merging (trust: propose)" down thirty
    consecutive lines. What differs between them is the size of the change,
    which is also what says which one to open first.
    """
    made = record(
        "demo",
        "needs-review",
        plan=plan_of(Recipe("a\nb\nc\n", {}, ()), rendered="a\nx\ny\nc\n"),
    )
    assert made.reason == "+2 -1 in the recipe"


def test_a_held_feedstock_is_named_for_what_holds_it_not_the_rung() -> None:
    """`google-cloud-redis` is held because swage would drop a requirement it
    cannot account for, and every command reported "not approved for automatic
    merging (trust: propose)" beside it -- in a bucket whose heading says a
    decision is needed, naming the one thing that is not that decision. The
    rung is not a finding, and the reason it supplies yields to any finding."""
    never = Decision("nothing", "needs-review", "`trust` is `never` for this feedstock")
    made = record(
        "demo", "needs-review", plan=plan_of(findings=(REMOVAL,)), decision=never
    )
    assert made.reason == (
        "a requirement would be removed without review: `google-api-core`"
    )


def test_the_rung_is_the_line_where_it_is_the_whole_story() -> None:
    """`trust: never` finds nothing else, and explains a run that wrote nothing."""
    never = "`trust` is `never` for this feedstock"
    made = record(
        "demo",
        "needs-review",
        decision=Decision("nothing", "needs-review", never),
        plan=plan_of(Recipe("a\n", {}, ()), rendered="b\n"),
    )
    assert made.reason == never
