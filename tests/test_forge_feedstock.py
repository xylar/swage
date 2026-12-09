"""Tests for reading a feedstock at a commit (design-v1.md 3.5).

The thing worth pinning is about absence: a missing `recipe/recipe.yaml` means
the feedstock is v0 and gets routed to migration rather than reported as
broken.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence

import pytest

from swage.forge import (
    CiSupport,
    ForgeError,
    GitHub,
    read_ci_support,
    read_feedstock,
)
from swage.forge.feedstock import read_variant_configs

RECIPE = "context:\n  version: '1.0'\nrequirements:\n  run:\n    - python\n"


class FakeGitHub:
    """Answers contents reads from a mapping of path -> text."""

    def __init__(self, **files: str) -> None:
        self.files = files
        self.reads: list[str] = []

    def __call__(self, argv: Sequence[str]) -> str:
        path = next(part for part in argv if part.startswith("repos/"))
        wanted = path.split("/contents/", 1)[1]
        self.reads.append(wanted)
        if wanted in self.files:
            content = base64.b64encode(self.files[wanted].encode()).decode()
            return json.dumps({"encoding": "base64", "content": content})
        if wanted == ".ci_support" and any(
            name.startswith(".ci_support/") for name in self.files
        ):
            return json.dumps(
                [
                    {"name": name.split("/", 1)[1], "type": "file"}
                    for name in self.files
                    if name.startswith(".ci_support/")
                ]
            )
        raise _not_found(wanted)


def _not_found(path: str) -> Exception:
    from swage.forge import NotFound

    return NotFound(f"gh: Not Found (HTTP 404) for {path}")


def test_a_v1_recipe_is_read_at_the_given_ref() -> None:
    runner = FakeGitHub(**{"recipe/recipe.yaml": RECIPE})
    files = read_feedstock(GitHub(run=runner), "demo", "abc123")
    assert files.recipe == RECIPE
    assert files.v0 is False
    assert files.repo == "conda-forge/demo-feedstock"


def test_a_v0_feedstock_is_routed_rather_than_reported_as_broken() -> None:
    """The most common condition in the fleet must not look like a corrupt file."""
    runner = FakeGitHub(**{"recipe/meta.yaml": "{% set name = 'demo' %}\n"})
    files = read_feedstock(GitHub(run=runner), "demo", "abc123")
    assert files.v0 is True
    assert files.recipe is None


def test_a_feedstock_with_neither_recipe_is_a_failure() -> None:
    runner = FakeGitHub()
    with pytest.raises(ForgeError, match="has neither"):
        read_feedstock(GitHub(run=runner), "demo", "abc123")


def test_reading_a_recipe_reads_nothing_else() -> None:
    """One file per feedstock, at several hundred feedstocks per sweep.

    `recipe/conda_build_config.yaml` used to be fetched here for a
    build-variant refusal that has since been narrowed to what the recipe
    itself says (design-v1.md 3.3.5), so nothing reads it any more.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            "recipe/conda_build_config.yaml": "mpi:\n  - nompi\n  - mpich\n",
        }
    )
    read_feedstock(GitHub(run=runner), "demo", "abc123")
    assert runner.reads == ["recipe/recipe.yaml"]


def test_reading_the_recipe_does_not_read_ci_support() -> None:
    """They are separate reads because a caller learns it needs the floor late.

    55 of the 60 noarch feedstocks in the maintainer's checkouts refer to
    `${{ python_min }}` without setting it, so the floor almost always comes
    from `.ci_support` -- but only the recipe can say so, and a flag on this
    call would mean reading the recipe twice to find out.
    """
    runner = FakeGitHub(
        **{"recipe/recipe.yaml": RECIPE, ".ci_support/linux_64_.yaml": "python_min:\n"}
    )
    read_feedstock(GitHub(run=runner), "demo", "abc123")
    assert ".ci_support" not in runner.reads


def test_one_ci_support_file_is_enough() -> None:
    """`python_min` cannot differ per architecture, so the first is the answer."""
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_.yaml": "python_min:\n- '3.10'\n",
            ".ci_support/osx_64_.yaml": "python_min:\n- '3.10'\n",
            ".ci_support/win_64_.yaml": "python_min:\n- '3.10'\n",
        }
    )
    found = read_ci_support(GitHub(run=runner), "demo", "abc123")
    assert len(found.files) == 1
    assert found.files[0][0] == "linux_64_.yaml"
    assert "python_min" in found.files[0][1]


def test_the_variant_names_say_which_pythons_are_built() -> None:
    """The matrix an architecture-specific output is built over.

    Nothing in the recipe states it, and conda-smithy writes `python_min` only
    for a feedstock that builds a noarch python package -- so for a compiled
    one the variant names are the whole answer. `cp314t` is the free-threaded
    build of 3.14 rather than a release of its own, and `migrations/` is not a
    variant at all.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_python3.10.____cpython.yaml": "python_min: '3.10'\n",
            ".ci_support/linux_aarch64_python3.12.____cpython.yaml": "python:\n",
            ".ci_support/osx_arm64_python3.14.____cp314.yaml": "python:\n",
            ".ci_support/win_64_python3.14.____cp314t.yaml": "python:\n",
        }
    )

    found = read_ci_support(GitHub(run=runner), "demo", "abc123")

    assert found.pythons == (10, 12, 14)


def test_several_python_min_values_are_read_from_the_variant_names() -> None:
    """A noarch package built once per range of pythons: conda-smithy names
    each variant by the `python_min` it is built from, and the floor is the
    lowest -- which sorting the names would make 3.10, not 3.9.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_python_min3.10.yaml": "python_min:\n- '3.10'\n",
            ".ci_support/linux_64_python_min3.9.yaml": "python_min:\n- '3.9'\n",
        }
    )

    found = read_ci_support(GitHub(run=runner), "demo", "abc123")

    assert found.python_mins == ("3.9", "3.10")
    assert found.files[0][0] == "linux_64_python_min3.9.yaml"


def test_one_python_min_is_not_a_set_of_ranges() -> None:
    """conda-smithy names only a key that varies, and `is_python_min` is a
    different key altogether.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_is_python_mintruepython3.11.____cpython.yaml": (
                "python_min:\n- '3.10'\n"
            ),
            ".ci_support/linux_64_is_python_minfalsepython3.12.____cpython.yaml": (
                "python_min:\n- '3.10'\n"
            ),
        }
    )

    assert read_ci_support(GitHub(run=runner), "demo", "abc123").python_mins == ()


def test_a_feedstock_conda_smithy_never_rendered_has_no_ci_support() -> None:
    """The planner stops rather than assuming a floor, and says so."""
    runner = FakeGitHub(**{"recipe/recipe.yaml": RECIPE})
    assert read_ci_support(GitHub(run=runner), "demo", "abc123") == CiSupport()


def test_an_ordinary_noarch_feedstock_renders_one_platform() -> None:
    """One artifact, and `linux_64` is the only thing conda-smithy renders.

    This is the whole fleet bar three, and it is the reading that makes more
    than one platform mean something.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_.yaml": "python_min:\n- '3.10'\n",
        }
    )

    assert read_ci_support(GitHub(run=runner), "demo", "abc123").platforms == ("linux",)


def test_noarch_platforms_renders_one_variant_per_platform() -> None:
    """The fourth build model, as conda-smithy leaves it on disk.

    `colorlog` and `click` render exactly these two names and `poetry` adds
    `osx_64_.yaml`; the recipes say `if: win` and `if: unix` accordingly. The
    listing is read rather than `conda-forge.yml` because it is what was
    actually rendered from it.
    """
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/linux_64_.yaml": "python_min:\n- '3.10'\n",
            ".ci_support/win_64_.yaml": "python_min:\n- '3.10'\n",
        }
    )

    found = read_ci_support(GitHub(run=runner), "demo", "abc123")

    assert found.platforms == ("linux", "win")


def test_platforms_are_ordered_as_a_recipe_writes_them() -> None:
    """`osx` before `win`, which alphabetical order would not give."""
    runner = FakeGitHub(
        **{
            "recipe/recipe.yaml": RECIPE,
            ".ci_support/win_64_python3.12.____cpython.yaml": "python:\n",
            ".ci_support/osx_arm64_python3.12.____cpython.yaml": "python:\n",
            ".ci_support/linux_ppc64le_python3.12.____cpython.yaml": "python:\n",
        }
    )

    found = read_ci_support(GitHub(run=runner), "demo", "abc123")

    assert found.platforms == ("linux", "osx", "win")


def test_the_ref_is_carried_through_to_every_read() -> None:
    runner = FakeGitHub(**{"recipe/recipe.yaml": RECIPE})
    read_feedstock(GitHub(run=runner), "demo", "4a2f1c8")
    assert runner.reads[0] == "recipe/recipe.yaml"


def test_one_variant_config_is_read_per_operating_system() -> None:
    """What a conversion is rendered against: one file for each platform it
    builds on, the 64-bit x86 one where there are several, and `migrations/`
    is not a variant.
    """
    runner = FakeGitHub(
        **{
            ".ci_support/linux_64_mpimpich.yaml": "mpi:\n- mpich\n",
            ".ci_support/linux_64_mpiopenmpi.yaml": "mpi:\n- openmpi\n",
            ".ci_support/linux_aarch64_mpimpich.yaml": "mpi:\n- mpich\n",
            ".ci_support/osx_arm64_mpimpich.yaml": "mpi:\n- mpich\n",
            ".ci_support/README": "",
        }
    )

    found = read_variant_configs(GitHub(run=runner), "demo", "abc123")

    assert found == (("linux-64", "mpi:\n- mpich\n"), ("osx-arm64", "mpi:\n- mpich\n"))
    assert runner.reads == [
        ".ci_support",
        ".ci_support/linux_64_mpimpich.yaml",
        ".ci_support/osx_arm64_mpimpich.yaml",
    ]


def test_a_feedstock_conda_smithy_never_rendered_has_no_variant_configs() -> None:
    runner = FakeGitHub(**{"recipe/recipe.yaml": RECIPE})
    assert read_variant_configs(GitHub(run=runner), "demo", "abc123") == ()
