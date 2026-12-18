"""A run dependency upstream declares and config leaves out (DESIGN.md §9.5).

`esmpy` is the case: upstream lists setuptools-git-versioning to run, as a
workaround for installing with pip, and the package needs it only to build.
"""

from __future__ import annotations

import pytest

from swage.config import Layered, MappingLayer, load_config
from swage.mapping import NameResolver, StaticPackageIndex
from swage.plan import PlannedSection, PythonMin, plan_section
from swage.recipe import read_recipe
from swage.upstream import parse_pyproject

from .conftest import WriteTree, output_for

INDEX = StaticPackageIndex.of(
    "numpy", "python", "setuptools", "setuptools-git-versioning"
)

UPSTREAM = """\
[build-system]
requires = ["setuptools", "setuptools-git-versioning"]

[project]
name = "demo"
version = "2.0.0"
dependencies = [
    "numpy >=1.19",
    'setuptools_git_versioning; python_version >= "3.10"',
]
"""

RECIPE = """\
package:
  name: demo
  version: 2.0.0

requirements:
  host:
    - python
    - setuptools
    - setuptools-git-versioning
  run:
    - python
    - numpy >=1.19
"""

LINE = "    - setuptools-git-versioning\n"
CONDITIONAL = (
    '    - if: match(python, ">=3.10")\n      then: setuptools-git-versioning\n'
)


def _section(write_tree: WriteTree, name: str, recipe: str = RECIPE) -> PlannedSection:
    root = write_tree(
        {
            "defaults.yaml": "trust: never\nrecipe_owned:\n  names: [python, pip]\n",
            "feedstocks/demo.yaml": "feedstock: demo\n",
        }
    )
    return plan_section(
        read_recipe(recipe).blocks[f"/requirements/{name}"],
        parse_pyproject(UPSTREAM),
        load_config(root).for_feedstock("demo"),
        NameResolver(Layered((MappingLayer("config/name-map.yaml", {}),)), INDEX),
        output_for(
            PythonMin("3.10", "recipe"),
            excluded=frozenset({"setuptools-git-versioning"}),
        ),
    )


def test_an_excluded_dependency_is_not_added(write_tree: WriteTree) -> None:
    section = _section(write_tree, "run")

    assert [item.text for item in section.requirements] == ["python", "numpy >=1.19"]
    assert section.dropped == ()


@pytest.mark.parametrize("stated", [LINE, CONDITIONAL])
def test_an_excluded_dependency_the_recipe_has_is_removed(
    write_tree: WriteTree, stated: str
) -> None:
    """What swage itself wrote to esmpy before config said otherwise."""
    section = _section(write_tree, "run", RECIPE + stated)

    assert [item.text for item in section.requirements] == ["python", "numpy >=1.19"]
    assert [removal.fate for removal in section.dropped] == ["excluded"]
    assert section.unexplained == ()


def test_host_still_builds_with_it(write_tree: WriteTree) -> None:
    section = _section(write_tree, "host")

    assert "setuptools-git-versioning" in [item.text for item in section.requirements]
    assert section.dropped == ()
