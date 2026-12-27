"""Tests for `swage apply` (DESIGN.md §12.1).

Against a real git repository in a temporary directory rather than a fake
runner, because the working tree is both what `apply` reads and what it
writes: what is worth pinning is that the commits land on the branch the
checkout has out, that a dry run leaves it as it was, and that GitHub is asked
for one file of the feedstock's: the recipe on its default branch, which says
what version the checkout bumps from. Who wrote a commit is asked of GitHub
too, by hash, which is the same answer whichever copy holds it.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from swage.cli import ExitCode, main
from swage.cli.apply import NEVER, run_apply
from swage.cli.pipeline import NameSources
from swage.config import MappingLayer
from swage.forge import (
    COMMIT_SUBJECT,
    CONVERSION_SUBJECT,
    Checkout,
    ForgeError,
    Git,
    NotFound,
    Runner,
    run_gh,
)
from swage.mapping import StaticPackageIndex

from .test_cli_scan import (
    BASE_RECIPE,
    PREVIOUS_SDIST,
    PREVIOUS_SHA256,
    PREVIOUS_URL,
    RECIPE,
    RUN_MATCHING,
    SHA256,
    STALE_RECIPE,
    URL,
    _file,
    fetcher,
    recipe_text,
)
from .test_cli_update import FORGE_YML, META_YAML, tree_at

ORIGIN = "https://github.com/conda-forge/demo-feedstock.git"


@pytest.fixture
def names() -> NameSources:
    return NameSources(
        StaticPackageIndex.of("requests", "pandas", "flit-core", "leftover"),
        MappingLayer("grayskull pypi mapping", {}),
    )


def git(root: Path, *argv: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *argv], check=True, text=True, capture_output=True
    ).stdout.strip()


def checkout_of(
    tmp_path: Path, files: dict[str, str], remotes: Sequence[str] = (ORIGIN,)
) -> Path:
    """A feedstock checkout with ``files`` committed on a branch of its own."""
    root = tmp_path / "demo-feedstock"
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    for index, url in enumerate(remotes):
        git(root, "remote", "add", "origin" if index == 0 else f"fork{index}", url)
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "--message", "Start")
    git(root, "switch", "--quiet", "--create", "fix")
    return root


def git_only(argv: Sequence[str]) -> str:
    """A runner that runs git and refuses everything else."""
    assert argv[0] == "git", f"asked GitHub: {' '.join(argv)}"
    return run_gh(argv)


def publishing(files: dict[str, str]) -> Runner:
    """A runner that runs git, answers for ``files`` on the feedstock's default
    branch, and refuses everything else: any other file of the feedstock's is
    the working tree's to answer for.
    """
    repo = "repos/conda-forge/demo-feedstock"
    recipes = [f"{repo}/contents/recipe/{name}" for name in ("recipe", "meta")]

    def runner(argv: Sequence[str]) -> str:
        if argv[0] == "git":
            return run_gh(argv)
        if repo in argv:
            return json.dumps({"default_branch": "main"})
        path = next((part for part in argv if part[:-5] in recipes), None)
        assert path is not None, f"asked GitHub: {' '.join(argv)}"
        assert "ref=main" in argv
        wanted = path.split("/contents/", 1)[1]
        if wanted not in files:
            raise NotFound(f"gh: Not Found (HTTP 404) for {wanted}")
        return _file(files[wanted])

    return runner


def apply(
    root: Path,
    tree: Any,
    names: NameSources,
    write: bool = True,
    published: dict[str, str] | None = None,
    **archives: bytes,
) -> Any:
    """Apply to ``root``, whose default branch on GitHub holds ``published``,
    or the release the checkout is already at.
    """
    if published is None:
        published = {"recipe/recipe.yaml": RECIPE}
    run = run_apply(
        Checkout.open(root, run=publishing(published)),
        Git(run=git_only),
        tree,
        names,
        write=write,
        fetch=fetcher(**archives),
    )
    return run.feedstocks[0]


def test_the_dependency_update_is_committed_to_the_branch_checked_out(
    tmp_path: Path, names: NameSources
) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": STALE_RECIPE})
    start = git(root, "rev-parse", "HEAD")

    record = apply(root, tree_at(tmp_path, "propose"), names)

    assert record.outcome == "committed"
    assert record.head == start
    assert git(root, "rev-parse", "--abbrev-ref", "HEAD") == "fix"
    assert git(root, "log", "--format=%s", f"{start}..") == COMMIT_SUBJECT
    assert (root / "recipe" / "recipe.yaml").read_text() == RECIPE
    assert git(root, "status", "--porcelain") == ""
    assert any(note.startswith("committed to fix: ") for note in record.notes)


def test_a_dry_run_commits_nothing_and_says_what_it_would(
    tmp_path: Path, names: NameSources
) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": STALE_RECIPE})
    start = git(root, "rev-parse", "HEAD")

    record = apply(root, tree_at(tmp_path, "propose"), names, write=False)

    assert git(root, "rev-parse", "HEAD") == start
    assert (root / "recipe" / "recipe.yaml").read_text() == STALE_RECIPE
    assert record.outcome == "committed"
    assert "would commit to fix: the dependency update" in record.notes


def test_a_recipe_that_already_matches_gets_no_commit(
    tmp_path: Path, names: NameSources
) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": RECIPE})
    start = git(root, "rev-parse", "HEAD")

    record = apply(root, tree_at(tmp_path, "propose"), names)

    assert record.outcome == "unchanged"
    assert git(root, "rev-parse", "HEAD") == start


def test_trust_never_keeps_swage_out_of_a_checkout_too(
    tmp_path: Path, names: NameSources
) -> None:
    """The rung's reasons are about swage editing the recipe, which is what
    a commit here would do.
    """
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": STALE_RECIPE})
    start = git(root, "rev-parse", "HEAD")

    record = apply(root, tree_at(tmp_path, "never"), names)

    assert record.outcome == "needs-review"
    assert record.reason == NEVER
    assert git(root, "rev-parse", "HEAD") == start


def test_a_v0_recipe_is_converted_then_updated_in_two_commits(
    tmp_path: Path, names: NameSources
) -> None:
    """No bot pull request needed, and no version update either: the
    conversion rides along with a dependency fix somebody chose to make.
    """
    root = checkout_of(
        tmp_path, {"recipe/meta.yaml": META_YAML, "conda-forge.yml": FORGE_YML}
    )
    start = git(root, "rev-parse", "HEAD")

    record = apply(root, tree_at(tmp_path, "propose"), names)

    subjects = git(root, "log", "--reverse", "--format=%s", f"{start}..")
    assert subjects.splitlines() == [CONVERSION_SUBJECT, COMMIT_SUBJECT]
    assert not (root / "recipe" / "meta.yaml").exists()
    assert "rattler-build" in (root / "conda-forge.yml").read_text()
    assert record.outcome == "committed"
    assert any(note.startswith("rerender before this merges") for note in record.notes)


#: 2.0.0 with a line only 1.0.0 declared, as a version bumped by hand has it.
BUMPED = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - leftover >=1.0\n")

#: 1.0.0 on a default branch nobody has converted.
V0_BASE = (
    META_YAML.replace('"2.0.0"', '"1.0.0"')
    .replace(URL, PREVIOUS_URL)
    .replace(SHA256, PREVIOUS_SHA256)
)


@pytest.mark.parametrize(
    "published",
    [{"recipe/recipe.yaml": BASE_RECIPE}, {"recipe/meta.yaml": V0_BASE}],
    ids=["v1", "v0"],
)
def test_a_dependency_dropped_by_a_bump_made_by_hand_is_a_removal(
    tmp_path: Path, names: NameSources, published: dict[str, str]
) -> None:
    """The version on the default branch is the one the checkout bumps from.

    `flask-babel` 5.0.0 dropped `pytz`, and `apply` reported it as unaccounted
    for because it read no earlier release.
    """
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": BUMPED})

    record = apply(
        root,
        tree_at(tmp_path, "propose"),
        names,
        published=published,
        previous=PREVIOUS_SDIST,
    )

    assert [finding.said for finding in record.findings] == [
        "would remove `leftover >=1.0` (gone in 2.0.0)"
    ]


def test_a_later_version_on_the_default_branch_is_no_previous_version(
    tmp_path: Path, names: NameSources
) -> None:
    """A maintenance branch: a dependency the later release declares was not
    dropped by this earlier one, so the line is kept and asked about.
    """
    declared_later = recipe_text(
        "3.0.0", PREVIOUS_URL, PREVIOUS_SHA256, RUN_MATCHING + "    - leftover >=1.0\n"
    )
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": BUMPED})

    record = apply(
        root,
        tree_at(tmp_path, "propose"),
        names,
        published={"recipe/recipe.yaml": declared_later},
        previous=PREVIOUS_SDIST,
    )

    assert [finding.kind for finding in record.findings] == ["unaccounted"]
    assert "no earlier release was read" in record.findings[0].said


@pytest.mark.parametrize(
    "published",
    [{"recipe/recipe.yaml": RECIPE}, {"recipe/recipe.yaml": BASE_RECIPE}, {}],
    ids=["same version", "yanked release", "no recipe"],
)
def test_without_a_previous_version_the_line_is_kept(
    tmp_path: Path, names: NameSources, published: dict[str, str]
) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": BUMPED})

    record = apply(root, tree_at(tmp_path, "propose"), names, published=published)

    assert [finding.kind for finding in record.findings] == ["unaccounted"]
    assert "leftover" in (root / "recipe" / "recipe.yaml").read_text()


def test_uncommitted_changes_are_refused_before_anything_is_read(
    tmp_path: Path,
) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": STALE_RECIPE})
    (root / "recipe" / "recipe.yaml").write_text(RECIPE)

    with pytest.raises(ForgeError, match="uncommitted changes"):
        Checkout.open(root, run=git_only)


def test_a_fork_and_conda_forge_name_the_same_feedstock(tmp_path: Path) -> None:
    root = checkout_of(
        tmp_path,
        {"recipe/recipe.yaml": RECIPE},
        remotes=(ORIGIN, "git@github.com:someone/demo-feedstock.git"),
    )

    assert Checkout.open(root, run=git_only).feedstock == "demo"


def test_a_checkout_naming_no_feedstock_is_refused(tmp_path: Path) -> None:
    root = checkout_of(
        tmp_path,
        {"recipe/recipe.yaml": RECIPE},
        remotes=("https://github.com/someone/elsewhere.git",),
    )

    with pytest.raises(ForgeError, match="cannot tell which feedstock"):
        Checkout.open(root, run=git_only)


def test_the_feedstock_is_read_from_disk_and_nothing_else_is(tmp_path: Path) -> None:
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": RECIPE})
    asked: list[list[str]] = []

    def runner(argv: Sequence[str]) -> str:
        if argv[0] == "git":
            return run_gh(argv)
        asked.append(list(argv))
        return '{"encoding": "base64", "content": "aGk="}'

    checkout = Checkout.open(root, run=runner)
    repo = "conda-forge/demo-feedstock"

    assert checkout.file(repo, "recipe/recipe.yaml", checkout.head) == RECIPE
    with pytest.raises(NotFound):
        checkout.file(repo, "recipe/meta.yaml", checkout.head)
    with pytest.raises(NotFound):
        checkout.api(f"repos/{repo}/contents/.ci_support")
    assert asked == []
    assert checkout.file("someone/upstream", "pyproject.toml", "v1") == "hi"
    assert len(asked) == 1


def test_a_checkout_cannot_write_to_github(tmp_path: Path) -> None:
    checkout = Checkout.open(
        checkout_of(tmp_path, {"recipe/recipe.yaml": RECIPE}), run=git_only
    )

    with pytest.raises(ForgeError, match="writes nothing to GitHub"):
        checkout.comment("conda-forge/demo-feedstock", 1, "hello")


def test_the_command_refuses_a_directory_that_is_not_a_checkout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["apply", str(tmp_path)]) == ExitCode.FAILED
    assert "is not a git checkout" in capsys.readouterr().err


#: A wording swage once wrote itself, and drops as its own unless somebody
#: else is known to have written it (DESIGN.md §16).
RETIRED_NOTE = "# conditional for python <3.13"


def _applied_with_author(
    tmp_path: Path, names: NameSources, commit: dict[str, Any] | None
) -> str:
    """Apply to a checkout whose only commit GitHub knows as ``commit``,
    or not at all; return the recipe as committed.
    """
    stale = STALE_RECIPE.replace(
        "    - requests >=2.30.0\n", f"    {RETIRED_NOTE}\n    - requests >=2.30.0\n"
    )
    root = checkout_of(tmp_path, {"recipe/recipe.yaml": stale})

    github = publishing({"recipe/recipe.yaml": RECIPE})

    def runner(argv: Sequence[str]) -> str:
        if list(argv[:3]) == ["gh", "api", "graphql"]:
            # Who wrote a commit, asked by its hash: not a read of the
            # feedstock's files, which GitHub's copy might not match.
            return json.dumps({"data": {"repository": {"c0": commit}}})
        if argv[-1] == "user":
            return json.dumps({"login": "xylar"})
        return github(argv)

    run_apply(
        Checkout.open(root, run=runner),
        Git(run=git_only),
        tree_at(tmp_path, "propose"),
        names,
        write=True,
        fetch=fetcher(),
    )
    return (root / "recipe" / "recipe.yaml").read_text()


def test_another_maintainers_comment_survives_apply(
    tmp_path: Path, names: NameSources
) -> None:
    commit = {
        "author": {"name": "Filipe", "user": {"login": "ocefpaf"}},
        "authors": {"nodes": []},
    }
    assert RETIRED_NOTE in _applied_with_author(tmp_path, names, commit)


def test_a_commit_github_does_not_have_is_the_checkout_owners(
    tmp_path: Path, names: NameSources
) -> None:
    """Made here and not pushed, so it is the work of whoever runs swage."""
    assert RETIRED_NOTE not in _applied_with_author(tmp_path, names, None)
