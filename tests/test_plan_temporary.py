"""A temporary bound applies while the recipe has it (DESIGN.md §9.5).

`airflow` dropped `pyexasol !=1.1.1,!=2.0.0` and `snowflake-connector-python
!=4.4.0` and swage's next update put both back; `e3sm_diags` dropped
`regionmask >=0.6.2` and would have had it back on its next one.
"""

from __future__ import annotations

import pytest
from packaging.specifiers import SpecifierSet

from swage.config import load_config
from swage.mapping import NameResolver, StaticPackageIndex
from swage.plan import Plan, check, plan_recipe
from swage.plan.specifiers import enforces
from swage.recipe import read_recipe
from swage.run.budgets import FINDING_SAID, TERMINAL_LINE, words
from swage.upstream import RecipeUpstream, parse_pyproject

from .conftest import WriteTree

DEFAULTS = "trust: never\nrecipe_owned:\n  names: [python]\n"

UPSTREAM = (
    '[project]\nname = "e3sm_diags"\nversion = "3.3.0"\n'
    'dependencies = ["xcdat >=0.11.5", "numpy >=2.0"]\n'
)

RECIPE = """schema_version: 1

package:
  name: e3sm_diags
  version: 3.3.0

build:
  number: 0

requirements:
  run:
    - xcdat >=0.11.5
    - numpy >=2.0
"""

REQUIREMENT = """feedstock: demo
temporary_requirements:
  run:
    - line: regionmask >=0.6.2,<0.14
      reason: xcdat needs a newer regionmask than it asks for
"""

CONSTRAINT = """feedstock: demo
temporary_constraints:
  numpy:
    bound: "<2.4"
    reason: 2.4 breaks the plots
"""

#: Two of the outputs `airflow` builds, each with a bound of its own.
SPLIT_RECIPE = """schema_version: 1

recipe:
  name: demo-split
  version: 3.3.0

outputs:
  - package:
      name: one
    requirements:
      run:
        - numpy >=2.0
        - xcdat >=0.11.5
        - pyexasol !=1.1.1,!=2.0.0
  - package:
      name: two
    requirements:
      run:
        - numpy >=2.0
        - xcdat >=0.11.5
"""


def _plan(write_tree: WriteTree, feedstock: str, recipe: str = RECIPE) -> Plan:
    config = load_config(
        write_tree({"defaults.yaml": DEFAULTS, "feedstocks/demo.yaml": feedstock})
    ).for_feedstock("demo")
    return plan_recipe(
        read_recipe(recipe),
        RecipeUpstream.of(parse_pyproject(UPSTREAM)),
        config,
        NameResolver(
            config.name_map,
            StaticPackageIndex.of("xcdat", "numpy", "regionmask", "pyexasol"),
        ),
        None,
    )


def _with_line(line: str) -> str:
    return f"{RECIPE}    - {line}\n"


def _kinds(plan: Plan) -> list[str]:
    return [finding.kind for finding in plan.findings]


# --- temporary_requirements -------------------------------------------------


def test_a_requirement_the_recipe_has_is_kept_and_asked_about(
    write_tree: WriteTree,
) -> None:
    plan = _plan(write_tree, REQUIREMENT, _with_line("regionmask >=0.6.2,<0.14"))

    assert plan.unchanged
    assert _kinds(plan) == ["recheck"]


def test_a_requirement_the_recipe_dropped_stays_out_and_holds(
    write_tree: WriteTree,
) -> None:
    plan = _plan(write_tree, REQUIREMENT)

    assert plan.unchanged
    [finding] = plan.findings
    assert finding.kind == "stale-bound"
    assert not finding.withholds
    assert finding.said == (
        "`regionmask >=0.6.2,<0.14` was a temporary bound in the `run` "
        "requirements and is no longer there, so it was left out"
    )
    assert "temporary_requirements" in finding.remedy


def test_a_requirement_the_recipe_loosened_is_the_recipes(
    write_tree: WriteTree,
) -> None:
    """Kept as the maintainer wrote it, and explained by nothing."""
    plan = _plan(write_tree, REQUIREMENT, _with_line("regionmask >=0.6.2"))

    assert plan.unchanged
    assert _kinds(plan) == ["unaccounted", "stale-bound"]


def test_a_requirement_inside_a_condition_is_still_there(
    write_tree: WriteTree,
) -> None:
    recipe = f"{RECIPE}    - if: win\n      then: regionmask >=0.6.2,<0.14\n"
    plan = _plan(write_tree, REQUIREMENT, recipe)

    assert plan.unchanged
    assert "stale-bound" not in _kinds(plan)


def test_a_dropped_build_string_is_a_dropped_bound(write_tree: WriteTree) -> None:
    feedstock = REQUIREMENT.replace(
        "regionmask >=0.6.2,<0.14", "regionmask >=0.6.2 nompi_*"
    )
    plan = _plan(write_tree, feedstock, _with_line("regionmask >=0.6.2"))

    assert "nompi_*" not in plan.rendered
    assert "stale-bound" in _kinds(plan)


def test_an_entry_for_every_output_stands_while_one_has_it(
    write_tree: WriteTree,
) -> None:
    """Left out of the output that dropped it, and still one entry in use."""
    feedstock = REQUIREMENT.replace(
        "regionmask >=0.6.2,<0.14", '"pyexasol !=1.1.1,!=2.0.0"'
    )
    plan = _plan(write_tree, feedstock, SPLIT_RECIPE)

    assert plan.rendered.count("pyexasol") == 1
    assert _kinds(plan) == ["recheck"]


def test_an_entry_for_one_output_is_judged_by_that_output(
    write_tree: WriteTree,
) -> None:
    feedstock = """feedstock: demo
temporary_requirements:
  outputs:
    one:
      run:
        - line: "pyexasol !=1.1.1,!=2.0.0"
          reason: both releases are broken
    two:
      run:
        - line: "pyexasol !=1.1.1,!=2.0.0"
          reason: both releases are broken
"""
    plan = _plan(write_tree, feedstock, SPLIT_RECIPE)

    assert plan.rendered.count("pyexasol") == 1
    [stale] = [f for f in plan.findings if f.kind == "stale-bound"]
    assert stale.where == "`two`'s `run` requirements"


# --- temporary_constraints --------------------------------------------------


def test_a_constraint_the_recipe_has_is_kept_and_asked_about(
    write_tree: WriteTree,
) -> None:
    recipe = RECIPE.replace("numpy >=2.0", "numpy >=2.0,<2.4")
    plan = _plan(write_tree, CONSTRAINT, recipe)

    assert plan.unchanged
    assert _kinds(plan) == ["recheck"]


def test_a_constraint_survives_upstream_raising_its_floor(
    write_tree: WriteTree,
) -> None:
    """The recipe's line is older than the release being read."""
    recipe = RECIPE.replace("numpy >=2.0", "numpy >=1.26,<2.4")
    plan = _plan(write_tree, CONSTRAINT, recipe)

    assert "- numpy >=2.0,<2.4\n" in plan.rendered
    assert _kinds(plan) == ["recheck"]


def test_a_constraint_the_recipe_dropped_stays_out_and_holds(
    write_tree: WriteTree,
) -> None:
    plan = _plan(write_tree, CONSTRAINT)

    assert plan.unchanged
    [finding] = plan.findings
    assert finding.kind == "stale-bound"
    assert finding.said == (
        "`numpy <2.4` was a temporary bound in the recipe and is no longer "
        "there, so it was left out"
    )
    assert "temporary_constraints" in finding.remedy


def test_a_constraint_the_recipe_loosened_goes_to_upstreams(
    write_tree: WriteTree,
) -> None:
    recipe = RECIPE.replace("numpy >=2.0", "numpy >=2.0,<2.5")
    plan = _plan(write_tree, CONSTRAINT, recipe)

    assert "- numpy >=2.0\n" in plan.rendered
    assert _kinds(plan) == ["stale-bound"]


def test_a_templated_bound_is_read_through_the_context(write_tree: WriteTree) -> None:
    recipe = RECIPE.replace(
        "package:", 'context:\n  cap: "2.4"\n\npackage:', 1
    ).replace("numpy >=2.0", "numpy >=2.0,<${{ cap }}")

    assert _kinds(_plan(write_tree, CONSTRAINT, recipe)) == ["recheck"]


def test_a_constraint_swage_cannot_read_counts_as_there(
    write_tree: WriteTree,
) -> None:
    """It is no evidence that anybody removed the bound."""
    recipe = RECIPE.replace("numpy >=2.0", "numpy >=2.0,<${{ unknown }}")

    assert _kinds(_plan(write_tree, CONSTRAINT, recipe)) == ["recheck"]


# --- the comparison ---------------------------------------------------------


@pytest.mark.parametrize(
    "stated,bound,expected",
    [
        ("<2.4", "<2.4", True),
        (">=1,<2.3", "<2.4", True),
        ("<2.5", "<2.4", False),
        ("<=2.4", "<2.4", False),
        ("", "<2.4", False),
        ("", "", True),
        (">=0.21", "!=0.20.0", True),
        (">=0.19", "!=0.20.0", False),
        ("!=1.1.1", "!=1.1.1,!=2.0.0", False),
        ("==1.2.3", ">=1.2,<2", True),
        (">=1.2,<2", "==1.2.3", False),
        ("~=1.4", "<2", True),
        (">=1.4,<2", "~=1.4", True),
        ("==1.2.*", "==1.2.*", True),
        (">=1.3", "!=1.2.*", True),
        (">=1.2", "!=1.2.*", False),
        (">2", ">=2", True),
        (">=2", ">2", False),
    ],
)
def test_enforces(stated: str, bound: str, expected: bool) -> None:
    assert enforces(SpecifierSet(stated), SpecifierSet(bound)) is expected


def test_the_check_reads_in_budget(write_tree: WriteTree) -> None:
    [finding] = _plan(write_tree, REQUIREMENT).findings

    assert words(finding.said) <= FINDING_SAID
    assert words(check("stale-bound").failure) + 1 <= TERMINAL_LINE
