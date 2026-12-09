"""A noarch package built once per range of pythons.

conda-forge documents giving `python_min` several values in the feedstock's
variants file, so that one `noarch: python` recipe builds one package per
range, each conditioned on `match(python_min, ...)`. `.ci_support` then holds
one file per value. swage reads that as one artifact per range (DESIGN.md
§9.1), and writes every dependency whose ranges differ into one entry with a
branch per range, as the documentation does.

The one entry is `apache-airflow-providers-snowflake` 6.22.0, whose upstream
requires a connector >=5.1 on python 3.14 and snowpark, which caps the
connector below 5, on older pythons: no single noarch package can serve both.
`recipe.yaml` is the recipe as written by hand for that pull request;
`old_recipe.yaml` is what merged after a swage that wrote each dependency as
an entry of its own had pushed to it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from swage.config import load_config
from swage.mapping import NameResolver, StaticPackageIndex
from swage.plan import Plan, PlanError, PythonMin, plan_recipe
from swage.recipe import Conditional, Requirement, read_recipe
from swage.upstream import RecipeUpstream, parse_pyproject

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRY = (
    REPO_ROOT
    / "tests"
    / "corpus"
    / "python-min-variants"
    / ("apache-airflow-providers-snowflake")
)
FEEDSTOCK = "apache-airflow-providers-snowflake"
FLOOR = PythonMin("3.11", "linux_64_python_min3.11.yaml")


def planned(name: str, python_mins: tuple[str, ...] = ("3.11", "3.14")) -> Plan:
    config = load_config(REPO_ROOT / "config").for_feedstock(FEEDSTOCK)
    return plan_recipe(
        read_recipe((ENTRY / name).read_text(encoding="utf-8")),
        RecipeUpstream.of(
            parse_pyproject((ENTRY / "pyproject.toml").read_text(encoding="utf-8"))
        ),
        config,
        NameResolver(config.name_map, StaticPackageIndex.of()),
        FLOOR,
        python_mins=python_mins,
    )


def run_entries(plan: Plan) -> tuple[object, ...]:
    return read_recipe(plan.rendered).outputs[0].blocks["run"].content.entries


def test_the_recipe_as_written_by_hand_is_what_swage_writes() -> None:
    assert planned("recipe.yaml").unchanged


def test_one_entry_per_dependency_becomes_one_entry_per_range() -> None:
    """The python line and each dependency's per-range line, every note
    restored to the branch it explains.
    """
    expected = (ENTRY / "recipe.yaml").read_text(encoding="utf-8")
    assert planned("old_recipe.yaml").rendered == expected


def test_more_than_two_ranges_are_one_entry_each() -> None:
    """The documentation shows two; three have no `else:` to pair with."""
    entries = run_entries(planned("recipe.yaml", ("3.11", "3.13", "3.14")))
    conditions = [e.condition for e in entries if isinstance(e, Conditional)]
    assert conditions == [
        "match(python_min, '<3.13')",
        "match(python_min, '>=3.13') and match(python_min, '<3.14')",
        "match(python_min, '>=3.14')",
    ]
    first = next(e for e in entries if isinstance(e, Conditional))
    assert [r.text for r in first.then if isinstance(r, Requirement)][:2] == [
        "python >=${{ python_min }},<3.13",
        "asgiref >=2.3.0",
    ]


def test_a_floor_upstream_raises_is_left_to_a_person() -> None:
    """`context.python_min` would override every variant, so swage stops
    rather than writing it.
    """
    with pytest.raises(PlanError, match=r"raise 3\.10 in the recipe's variants file"):
        config = load_config(REPO_ROOT / "config").for_feedstock(FEEDSTOCK)
        plan_recipe(
            read_recipe((ENTRY / "recipe.yaml").read_text(encoding="utf-8")),
            RecipeUpstream.of(
                parse_pyproject((ENTRY / "pyproject.toml").read_text(encoding="utf-8"))
            ),
            config,
            NameResolver(config.name_map, StaticPackageIndex.of()),
            PythonMin("3.10", "linux_64_python_min3.10.yaml"),
            python_mins=("3.10", "3.14"),
        )


def test_ranges_and_noarch_platforms_together_are_refused() -> None:
    config = load_config(REPO_ROOT / "config").for_feedstock(FEEDSTOCK)
    with pytest.raises(PlanError, match="several python_min values"):
        plan_recipe(
            read_recipe((ENTRY / "recipe.yaml").read_text(encoding="utf-8")),
            RecipeUpstream.of(
                parse_pyproject((ENTRY / "pyproject.toml").read_text(encoding="utf-8"))
            ),
            config,
            NameResolver(config.name_map, StaticPackageIndex.of()),
            FLOOR,
            platforms=("linux", "win"),
            python_mins=("3.11", "3.14"),
        )
