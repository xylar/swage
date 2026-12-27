"""Tests for `swage scan` (design-v1.md 8).

No network, per design-v1.md 11: GitHub is a fake runner behind the real `GitHub`
choke point, and the upstream archive is a tar built here whose sha256 the
fixture recipe pins -- so the hash check that design-v1.md 3.6 makes a hard stop
is exercised rather than bypassed.

What is worth pinning here is the part that is genuinely this layer's: which
pull request swage acts on, which bucket a feedstock lands in, and that a
feedstock swage cannot read stops that feedstock rather than the sweep.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from swage.cli import ExitCode, main
from swage.cli.pipeline import (
    UNMAINTAINED,
    NameSources,
    config_layers,
    consider_feedstock,
    plan_at,
    select_feedstocks,
)
from swage.cli.scan import SCAN_DESCRIPTIONS, run_scan
from swage.config import ConfigError, MappingLayer, load_config
from swage.forge import ForgeError, GitHub, NotFound
from swage.mapping import StaticPackageIndex
from swage.run import SCHEMA_VERSION, render_summary

from .conftest import CONFIG_ROOT, WriteTree

PYPROJECT = """\
[build-system]
requires = ["flit_core==3.12.0"]

[project]
name = "demo"
version = "2.0.0"
dependencies = ["requests>=2.31.0", "pandas>=2.1.0"]
"""

PREVIOUS_PYPROJECT = """\
[build-system]
requires = ["flit_core==3.12.0"]

[project]
name = "demo"
version = "1.0.0"
dependencies = ["requests>=2.31.0", "pandas>=2.1.0", "leftover>=1.0"]
"""


def sdist(pyproject: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        payload = pyproject.encode("utf-8")
        info = tarfile.TarInfo("demo-2.0.0/pyproject.toml")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


SDIST = sdist(PYPROJECT)
PREVIOUS_SDIST = sdist(PREVIOUS_PYPROJECT)
SHA256 = hashlib.sha256(SDIST).hexdigest()
PREVIOUS_SHA256 = hashlib.sha256(PREVIOUS_SDIST).hexdigest()

URL = "https://example.invalid/demo-2.0.0.tar.gz"
PREVIOUS_URL = "https://example.invalid/demo-1.0.0.tar.gz"


def recipe_text(version: str, url: str, sha: str, run: str) -> str:
    return f"""\
context:
  version: {version!r}
  python_min: '3.10'

package:
  name: demo
  version: ${{{{ version }}}}

source:
  url: {url}
  sha256: {sha}

build:
  noarch: python

requirements:
  host:
    - python ${{{{ python_min }}}}.*
    - pip
    - flit-core ==3.12.0
  run:
{run}
"""


RUN_MATCHING = """\
    - python >=${{ python_min }}
    - requests >=2.31.0
    - pandas >=2.1.0
"""

RUN_STALE = """\
    - python >=${{ python_min }}
    - requests >=2.30.0
    - pandas >=2.1.0
"""

RECIPE = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING)
STALE_RECIPE = recipe_text("2.0.0", URL, SHA256, RUN_STALE)
BASE_RECIPE = recipe_text("1.0.0", PREVIOUS_URL, PREVIOUS_SHA256, RUN_MATCHING)


class FakeGitHub:
    """A runner answering the reads scan makes, and refusing anything else.

    `statuses` is what CI has said about the pull request's head, and the
    default is that it has said nothing: a bot pull request whose builds have
    not reported yet is the ordinary case, and it is the one that keeps a
    no-change feedstock waiting rather than merged (design-v1.md 5.2).
    """

    def __init__(
        self,
        pulls: Sequence[dict[str, Any]] = (),
        files: dict[str, str] | None = None,
        teams: Sequence[str] = (),
        statuses: Sequence[dict[str, Any]] = (),
        mergeable: bool | None = True,
        base_recipe: str | None = None,
        comments: Sequence[str] = (),
        base_files: dict[str, str] | None = None,
        ci_support: Sequence[str] = (),
    ) -> None:
        self.pulls = list(pulls)
        self.files = files if files is not None else {"recipe/recipe.yaml": RECIPE}
        self.teams = list(teams)
        self.statuses = list(statuses)
        self.mergeable = mergeable
        #: What the base branch carries, for a test whose pull request bumps
        #: from something other than the module's own previous release.
        self.base_recipe = base_recipe if base_recipe is not None else BASE_RECIPE
        #: What the pull request already carries, which is what stops swage
        #: saying the same thing twice (DESIGN.md §3.1).
        self.comments = list(comments)
        #: Files the base branch carries in place of ``files``, for a v0
        #: recipe whose version the pull request moves.
        self.base_files = base_files or {}
        #: The rendered variant configs' names, for an arch recipe built once
        #: per python they list.
        self.ci_support = list(ci_support)
        self.argvs: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str:
        self.argvs.append(list(argv))
        assert "--method" in argv and argv[argv.index("--method") + 1] == "GET", (
            "every read must pass --method GET (design-v1.md 3.5)"
        )
        path = next(part for part in argv if "/" in part and not part.startswith("-"))
        if path == "user/repos":
            return json.dumps(
                [
                    [
                        {"name": f"{name}-feedstock", "owner": {"login": "conda-forge"}}
                        for name in self.teams
                    ]
                ]
            )
        if path.endswith("/pulls"):
            return json.dumps(self.pulls)
        if path.endswith("/statuses"):
            return json.dumps([self.statuses])
        if path.endswith("/check-suites"):
            return json.dumps({"check_suites": []})
        if path.endswith("/comments"):
            return json.dumps([[{"body": body} for body in self.comments]])
        if "/pulls/" in path:
            return json.dumps({"merged": False, "mergeable": self.mergeable})
        return self._contents(path, argv)

    def _contents(self, path: str, argv: Sequence[str]) -> str:
        wanted = path.split("/contents/", 1)[1]
        ref = next(
            (part.split("=", 1)[1] for part in argv if part.startswith("ref=")), ""
        )
        # The base branch carries the recipe as it stands without the pull
        # request, which is what says the version moved (design-v1.md 3.4.1).
        if ref == "main" and wanted == "recipe/recipe.yaml":
            if "recipe/meta.yaml" in self.base_files:
                raise NotFound(f"gh: Not Found (HTTP 404) for {wanted}")
            return _file(self.base_recipe)
        if ref == "main" and wanted in self.base_files:
            return _file(self.base_files[wanted])
        if wanted == ".ci_support":
            return json.dumps(
                [{"name": name, "type": "file"} for name in self.ci_support]
            )
        if wanted.removeprefix(".ci_support/") in self.ci_support:
            return _file("channel_targets:\n- conda-forge main\n")
        if wanted in self.files:
            return _file(self.files[wanted])
        # A directory lists the files under it, as GitHub does.
        listed = [
            {"name": name.rsplit("/", 1)[1], "type": "file"}
            for name in self.files
            if name.startswith(f"{wanted}/")
        ]
        if listed:
            return json.dumps(listed)
        raise NotFound(f"gh: Not Found (HTTP 404) for {wanted}")


def _file(text: str) -> str:
    return json.dumps(
        {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
    )


def pull(number: int = 7, created: str = "2026-08-01T00:00:00Z", **rest: Any) -> Any:
    entry = {
        "number": number,
        "title": f"demo v2.0.0 (#{number})",
        "user": {"login": "regro-cf-autotick-bot"},
        "head": {
            "sha": f"sha{number}",
            "ref": f"2.0.0_{number}",
            "repo": {"full_name": "regro-cf-autotick-bot/demo-feedstock"},
        },
        "base": {"ref": "main", "repo": {"archived": False}},
        "created_at": created,
        "labels": [],
    }
    entry.update(rest)
    return entry


def fetcher(**archives: bytes) -> Any:
    """Serve the pinned archives, and refuse anything else the way a 404 does.

    Leaving `previous` unserved is how a test says "this release was yanked",
    which is the case design-v1.md 3.3.7 leaves unclassified rather than dropped.
    """
    by_url = {URL: archives.get("current", SDIST)}
    if "previous" in archives:
        by_url[PREVIOUS_URL] = archives["previous"]

    def fetch(url: str) -> bytes:
        if url not in by_url:
            raise ForgeError(f"{url}: download failed: HTTP 404")
        return by_url[url]

    return fetch


@pytest.fixture
def names() -> NameSources:
    return NameSources(
        StaticPackageIndex.of("requests", "pandas", "flit-core", "leftover"),
        MappingLayer("grayskull pypi mapping", {}),
    )


@pytest.fixture
def config_root(tmp_path: Path) -> Path:
    """The shipped quirks database, plus a blessed `demo` feedstock.

    The real `config/` rather than a hand-written one, because a harness more
    permissive than reality hides bugs as readily as it invents them -- the
    build floor, the recipe-owned allowlist and the removal policy all come
    from the file the fleet is actually maintained by. `trust: auto` is the
    one addition, since blessing is opt-in and a `manual` feedstock fails G6
    before any other gate is worth asserting on.
    """
    root = tmp_path / "config"
    shutil.copytree(CONFIG_ROOT, root)
    (root / "feedstocks" / "demo.yaml").write_text(
        "feedstock: demo\ntrust: auto\n", encoding="utf-8"
    )
    return root


@pytest.fixture
def tree(config_root: Path) -> Any:
    return load_config(config_root)


def scan(runner: FakeGitHub, tree: Any, names: NameSources, **archives: bytes) -> Any:
    return consider_feedstock(
        GitHub(run=runner), tree, "demo", names, fetch=fetcher(**archives)
    )


def test_an_unmaintained_feedstock_is_never_acted_on(
    config_root: Path, names: NameSources
) -> None:
    """The path that writes, and the one nothing else could stop.

    An archived feedstock never reaches here: the pull request listing drops
    one, because a pull request carries its base repository. Nothing carries
    this, so a feedstock waiting on an archiving request would be updated and
    pushed to like any other. Pinned on a fake holding a real bot pull
    request, which is exactly the state that would have been acted on.
    """
    (config_root / "feedstocks" / "demo.yaml").write_text(
        "feedstock: demo\ntrust: auto\nunmaintained: upstream deleted it\n",
        encoding="utf-8",
    )
    runner = FakeGitHub()
    record = consider_feedstock(
        GitHub(run=runner), load_config(config_root), "demo", names, fetch=fetcher()
    )

    assert record.outcome == "skipped"
    assert record.reason == UNMAINTAINED
    assert record.stopped == "upstream deleted it"
    # Before the listing, so not one request is spent on it either.
    assert runner.argvs == []


def test_a_feedstock_with_no_bot_pull_request_is_unchanged(
    tree: Any, names: NameSources
) -> None:
    record = scan(FakeGitHub(pulls=[]), tree, names)

    assert record.outcome == "unchanged"
    # No detail, because 206 lines saying "no open bot PR" is the report
    # burying the nine that need reading (design-v1.md 9).
    assert record.reason == ""


def test_a_recipe_already_matching_upstream_is_labeled_and_not_pushed_to(
    tree: Any, names: NameSources
) -> None:
    """swage would change nothing, and CI has not finished: the label is all
    that is left to do, and `scan` reports it without doing it.

    Calling it `automerge` -- "pushed + labeled automerge" -- would name a
    commit that is never made.
    """
    record = scan(FakeGitHub(pulls=[pull()]), tree, names, previous=PREVIOUS_SDIST)

    assert record.outcome == "labeled"
    assert record.findings == ()


#: What a green feedstock's CI looks like: the linter, which every feedstock
#: has, reporting success on the pull request's head.
GREEN = [
    {
        "context": "conda-forge-linter",
        "state": "success",
        "updated_at": "2026-08-12T00:00:00Z",
    }
]


def test_a_path_b_pull_request_with_green_ci_is_reported_as_ready(
    tree: Any, names: NameSources
) -> None:
    """The end of path B, in the form it ships in first (design-v1.md 5.2, 10).

    Nothing is merged yet. What the run records is that every check swage
    would have waited for has passed -- which is the claim somebody audits by
    merging the same pull request by hand and comparing.
    """
    runner = FakeGitHub(pulls=[pull()], statuses=GREEN)
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert record.outcome == "ready-to-merge"
    assert record.merge_check is not None
    assert record.merge_check.verified
    assert [check.name for check in record.merge_check.checks] == ["linter"]
    # Named in the report rather than only counted, or nobody can audit it.
    assert record.reason == "CI passed: linter"


def test_a_path_b_pull_request_whose_ci_failed_wants_a_human(
    tree: Any, names: NameSources
) -> None:
    """Not swage's failure, and not something swage should come back to."""
    failed = [dict(GREEN[0], state="failure")]
    runner = FakeGitHub(pulls=[pull()], statuses=failed)
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert record.outcome == "needs-review"
    assert "linter" in record.reason


def test_a_path_b_pull_request_that_does_not_merge_cleanly_wants_a_human(
    tree: Any, names: NameSources
) -> None:
    runner = FakeGitHub(pulls=[pull()], statuses=GREEN, mergeable=False)
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert record.outcome == "needs-review"
    assert "rebase" in record.reason


def test_ci_is_not_checked_for_a_feedstock_swage_would_push_to(
    tree: Any, names: NameSources
) -> None:
    """CI on a changed recipe is conda-forge's business (design-v1.md 5.1).

    Asking anyway would be a dozen reads per feedstock buying an answer
    nothing acts on -- which over a sweep of several hundred is the difference
    between a command that runs in minutes and one that does not.
    """
    runner = FakeGitHub(pulls=[pull()], files={"recipe/recipe.yaml": STALE_RECIPE})
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert record.outcome == "automerge"
    assert record.merge_check is None
    assert not [argv for argv in runner.argvs if "statuses" in argv[-1]]


def test_a_stale_recipe_is_a_change(tree: Any, names: NameSources) -> None:
    runner = FakeGitHub(pulls=[pull()], files={"recipe/recipe.yaml": STALE_RECIPE})
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    bumped = [
        line
        for section in record.sections
        for line in section.lines
        if line.action == "bump"
    ]
    assert [line.text for line in bumped] == ["requests >=2.30.0 -> >=2.31.0"]
    # Path A: swage would push, and conda-forge decides on green CI.
    assert record.outcome in ("needs-review", "automerge")
    assert record.findings == ()


def test_the_previous_version_classifies_a_removal(
    tree: Any, names: NameSources
) -> None:
    """The second fetch design-v1.md 3.3.7 says the classification costs.

    `leftover` is in 1.0.0's metadata and not in 2.0.0's, which is the only
    evidence that lets swage call a line upstream-dropped rather than
    something a maintainer put there on purpose.
    """
    recipe = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - leftover >=1.0\n")
    runner = FakeGitHub(pulls=[pull()], files={"recipe/recipe.yaml": recipe})

    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    dropped = [
        line
        for section in record.sections
        for line in section.lines
        if line.action == "drop"
    ]
    assert [line.text for line in dropped] == ["leftover >=1.0"]
    assert record.outcome == "needs-review"
    removals = [finding for finding in record.findings if finding.kind == "removal"]
    assert len(removals) == 1
    assert "leftover" in removals[0].said


#: 1.0.0's recipe on a base branch nobody has converted yet.
V0_BASE = f"""\
{{% set version = "1.0.0" %}}

package:
  name: demo
  version: {{{{ version }}}}

source:
  url: {PREVIOUS_URL}
  sha256: {PREVIOUS_SHA256}

build:
  noarch: python

requirements:
  host:
    - python {{{{ python_min }}}}
    - pip
    - flit-core ==3.12.0
  run:
    - python >={{{{ python_min }}}}
    - requests >=2.31.0
    - pandas >=2.1.0
    - leftover >=1.0
"""


def test_a_previous_version_still_in_meta_yaml_classifies_a_removal(
    tree: Any, names: NameSources
) -> None:
    """The base stays v0 until the pull request that converts it merges.

    `flask-babel` #23 converted the recipe on a bump to 5.0.0, which dropped
    `pytz`. Looking for `recipe.yaml` alone found no previous version, so the
    line was kept and reported as being in no upstream version.
    """
    recipe = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - leftover >=1.0\n")
    runner = FakeGitHub(
        pulls=[pull()],
        files={"recipe/recipe.yaml": recipe},
        base_files={"recipe/meta.yaml": V0_BASE},
    )

    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert [
        line.text
        for section in record.sections
        for line in section.lines
        if line.action == "drop"
    ] == ["leftover >=1.0"]
    assert [finding.kind for finding in record.findings] == ["removal"]


def test_a_previous_version_that_will_not_convert_keeps_the_line(
    tree: Any, names: NameSources
) -> None:
    """The feedstock is planned all the same; only the removal goes unsaid."""
    recipe = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - leftover >=1.0\n")
    refused = V0_BASE.replace("  run:\n", "  {% if True %}\n  run:\n", 1) + (
        "  {% endif %}\n"
    )
    runner = FakeGitHub(
        pulls=[pull()],
        files={"recipe/recipe.yaml": recipe},
        base_files={"recipe/meta.yaml": refused},
    )

    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert [finding.kind for finding in record.findings] == ["unaccounted"]


def test_an_unreadable_previous_version_keeps_the_line(
    tree: Any, names: NameSources
) -> None:
    """A yanked release leaves the removal unclassified, so the line stays.

    swage does not delete on a guess, so the direction this failure falls in
    is the safe one (design-v1.md 3.3.7).
    """
    recipe = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - leftover >=1.0\n")
    runner = FakeGitHub(pulls=[pull()], files={"recipe/recipe.yaml": recipe})

    # No `previous` archive served: fetching 1.0.0's metadata fails.
    record = scan(runner, tree, names)

    kept = [
        line
        for section in record.sections
        for line in section.lines
        if line.text.startswith("leftover")
    ]
    assert [line.action for line in kept] == ["keep"]
    assert not any(
        line.action == "drop" for section in record.sections for line in section.lines
    )
    assert [finding.said for finding in record.findings] == [
        "`leftover >=1.0` is in `demo`'s `run` requirements and not in this "
        "upstream release (no earlier release was read)"
    ]


def test_the_newest_version_update_is_the_one_acted_on(
    tree: Any, names: NameSources
) -> None:
    """Superseded bumps pile up and only the newest is wanted (design-v1.md 3.4.1)."""
    runner = FakeGitHub(
        pulls=[
            pull(number=5, created="2026-07-01T00:00:00Z"),
            pull(number=9, created="2026-08-01T00:00:00Z"),
        ]
    )
    record = scan(runner, tree, names, previous=PREVIOUS_SDIST)

    assert record.pull_request == 9
    assert record.pull_requests == 2


def test_migrations_are_left_alone_counted_and_not_listed(
    tree: Any, names: NameSources
) -> None:
    """A rebuild changes no version, so there is nothing to reconcile, and no
    number of rebuilds stops the bot filing version updates: the record keeps
    the count and the summary says nothing (DESIGN.md §16)."""
    base = FakeGitHub(pulls=[pull(number=n) for n in (1, 2, 3, 4)])
    # Every pull request carries the recipe the base branch already has, so no
    # version moved.
    base.files = {"recipe/recipe.yaml": BASE_RECIPE}

    record = consider_feedstock(GitHub(run=base), tree, "demo", names, fetch=fetcher())

    assert record.outcome == "unchanged"
    assert record.reason == ""
    assert record.pull_requests == 4


def test_a_v0_feedstock_is_routed_rather_than_parsed(
    tree: Any, names: NameSources
) -> None:
    runner = FakeGitHub(pulls=[pull()], files={"recipe/meta.yaml": "{% set x = 1 %}"})

    record = scan(runner, tree, names)

    assert record.outcome == "needs-migration"
    assert record.pull_request == 7


def test_an_archived_feedstock_has_no_pull_requests_to_act_on(
    tree: Any, names: NameSources
) -> None:
    """Nothing can be pushed to it or merged into it (design-v1.md 3.4.1)."""
    runner = FakeGitHub(pulls=[pull(base={"ref": "main", "repo": {"archived": True}})])

    assert scan(runner, tree, names).outcome == "unchanged"


class Missing(FakeGitHub):
    def __call__(self, argv: Sequence[str]) -> str:
        raise NotFound("gh: Not Found (HTTP 404)")


def test_a_team_with_no_repository_is_not_a_failure(
    tree: Any, names: NameSources
) -> None:
    """`all-members` is org-wide -- one 404 in 487 (design-v1.md 3.4)."""
    record = consider_feedstock(
        GitHub(run=Missing()), tree, "demo", names, discovered=True
    )

    assert record.outcome == "unchanged"
    assert record.reason == ""


def test_a_named_feedstock_with_no_repository_is_a_failure(
    tree: Any, names: NameSources
) -> None:
    """`update -f microsoft-kiota-serialization-` said "no open bot PR", which
    reads as a feedstock that was found and is fine. A typed name that 404s is
    a typo, not `all-members`.
    """
    record = scan(Missing(), tree, names)

    assert record.outcome == "failed"
    assert record.stopped.splitlines() == [
        "no such feedstock",
        "  conda-forge/demo-feedstock does not exist -- check the name",
    ]


def test_an_unreadable_feedstock_stops_that_feedstock_only(
    tree: Any, names: NameSources
) -> None:
    """A sweep that aborts on the first bad recipe is a sweep nobody can run."""
    broken = FakeGitHub(
        pulls=[pull()], files={"recipe/recipe.yaml": "context:\n  version: '2.0.0'\n"}
    )
    good = FakeGitHub(pulls=[pull()])

    class Router:
        def __call__(self, argv: Sequence[str]) -> str:
            which = broken if "broken-feedstock" in " ".join(argv) else good
            return which(argv)

    run = run_scan(
        GitHub(run=Router()),
        tree,
        ["broken", "demo"],
        names,
        fetch=fetcher(previous=PREVIOUS_SDIST),
    )

    assert [record.outcome for record in run.feedstocks] == ["failed", "labeled"]
    assert run.needs_review is True


def test_a_hash_mismatch_stops_the_feedstock(tree: Any, names: NameSources) -> None:
    """swage reconciles against the bytes the recipe claims (design-v1.md 3.6)."""
    record = scan(
        FakeGitHub(pulls=[pull()]), tree, names, current=sdist("[project]\nname='x'\n")
    )

    assert record.outcome == "failed"
    assert "sha256 does not match" in record.stopped


def test_selecting_one_feedstock_never_lists_teams(
    tree: Any, names: NameSources
) -> None:
    """Naming a feedstock makes this a two-call operation, not a sweep."""
    runner = FakeGitHub()

    assert select_feedstocks(GitHub(run=runner), tree, feedstock=["demo"]) == ("demo",)
    assert runner.argvs == []


def test_selecting_several_feedstocks_covers_every_one(
    tree: Any, names: NameSources
) -> None:
    """The bug this replaced acted on the last name and said nothing.

    `--feedstock a --feedstock b` kept only `b`, reported `(1 scanned)`, and
    never mentioned `a` -- including on `update`, which writes.
    """
    runner = FakeGitHub()

    selected = select_feedstocks(
        GitHub(run=runner), tree, feedstock=["demo", "other", "third"]
    )

    assert selected == ("demo", "other", "third")
    assert runner.argvs == []


def test_the_order_given_is_the_order_covered(tree: Any, names: NameSources) -> None:
    """Not sorted: the report reads back the way the command was typed."""
    selected = select_feedstocks(
        GitHub(run=FakeGitHub()), tree, feedstock=["zebra", "alpha"]
    )

    assert selected == ("zebra", "alpha")


def test_a_feedstock_named_twice_is_covered_once(tree: Any, names: NameSources) -> None:
    """Repeating a name is a typo, not a request to act on it twice.

    It matters most on `update`: pushing to the same feedstock twice in one run
    would be two commits where the maintainer asked for one.
    """
    selected = select_feedstocks(
        GitHub(run=FakeGitHub()), tree, feedstock=["demo", "other", "demo"]
    )

    assert selected == ("demo", "other")


def test_selecting_a_family_filters_the_discovered_list(
    tree: Any, names: NameSources
) -> None:
    runner = FakeGitHub(
        teams=["apache-airflow-providers-amazon", "google-cloud-bigquery", "cartopy"]
    )

    selected = select_feedstocks(GitHub(run=runner), tree, family="airflow-providers")

    assert selected == ("apache-airflow-providers-amazon",)


def test_selecting_everything_takes_the_whole_discovered_list(
    tree: Any, names: NameSources
) -> None:
    runner = FakeGitHub(teams=["cartopy", "google-cloud-bigquery"])

    selected = select_feedstocks(GitHub(run=runner), tree, everything=True)

    assert selected == ("cartopy", "google-cloud-bigquery")


def test_an_unknown_family_is_named_rather_than_scanning_nothing(
    tree: Any, names: NameSources
) -> None:
    """Silently scanning zero feedstocks would look like a clean run."""
    runner = FakeGitHub(teams=["cartopy"])

    with pytest.raises(ConfigError, match="no such family 'gogle-cloud'"):
        select_feedstocks(GitHub(run=runner), tree, family="gogle-cloud")


def _wire_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    runner: FakeGitHub,
    names: NameSources,
) -> Path:
    """Point the command at the fakes and at a throwaway cache directory."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr("swage.forge.GitHub", lambda: GitHub(run=runner))
    monkeypatch.setattr("swage.forge.load_package_index", lambda **_: names.index)
    monkeypatch.setattr("swage.forge.load_grayskull_layer", lambda **_: names.grayskull)
    return tmp_path / "cache" / "swage" / "runs"


def test_the_command_writes_a_run_and_exits_zero_when_nothing_needs_you(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    config_root: Path,
    names: NameSources,
) -> None:
    runs = _wire_cli(monkeypatch, tmp_path, FakeGitHub(pulls=[]), names)

    code = main(
        ["--config-root", str(config_root), "scan", "--feedstock", "demo", "--quiet"]
    )

    assert code == ExitCode.OK
    out = capsys.readouterr().out
    assert "UNCHANGED (1)" in out
    assert "swage scan --feedstock demo" in out
    written = list(runs.glob("*/run.json"))
    assert len(written) == 1
    assert json.loads(written[0].read_text())["schema"] == SCHEMA_VERSION


def test_the_command_exits_one_when_something_needs_review(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    config_root: Path,
    names: NameSources,
) -> None:
    """`1` items need review, so a cron wrapper can alert on it (design-v1.md 9.1)."""
    runner = FakeGitHub(pulls=[pull()], files={"recipe/meta.yaml": "{% set x = 1 %}"})
    _wire_cli(monkeypatch, tmp_path, runner, names)

    code = main(
        ["--config-root", str(config_root), "scan", "--feedstock", "demo", "--quiet"]
    )

    assert code == ExitCode.NEEDS_REVIEW
    out = capsys.readouterr().out
    assert "NEEDS MIGRATION (1)" in out
    # Scan's wording, not update's: this command converts nothing.
    assert "`swage update --migrate` converts in place" in out


def test_the_report_never_claims_a_scan_pushed_anything(
    tree: Any, names: NameSources
) -> None:
    """The record's vocabulary is `update`'s; the sentences are not.

    An `automerge` record means the same thing whichever command produced it,
    which is what keeps two run.json comparable -- but a bucket reading
    "pushed + labeled automerge" would assert something this command cannot do.
    """
    runner = FakeGitHub(pulls=[pull()], files={"recipe/recipe.yaml": STALE_RECIPE})
    run = run_scan(
        GitHub(run=runner),
        tree,
        ["demo"],
        names,
        fetch=fetcher(previous=PREVIOUS_SDIST),
    )

    out = render_summary(run, descriptions=SCAN_DESCRIPTIONS, color=False)

    assert "AUTOMERGE (1)" in out
    assert "would push + label automerge" in out
    assert "pushed +" not in out


def test_the_report_names_every_feedstock_that_is_ready(
    tree: Any, names: NameSources
) -> None:
    """The bucket where nothing is wrong and the names matter most.

    These are the pull requests a person has to go and merge, because swage
    cannot (design-v1.md 5.2). A count would tell them something is waiting; the
    names and the link are what get them there.
    """
    run = run_scan(
        GitHub(run=FakeGitHub(pulls=[pull()], statuses=GREEN)),
        tree,
        ["demo"],
        names,
        fetch=fetcher(previous=PREVIOUS_SDIST),
    )

    out = render_summary(run, descriptions=SCAN_DESCRIPTIONS, color=False)

    assert "READY TO MERGE (1)" in out
    assert "demo" in out.split("READY TO MERGE (1)")[1]


def test_the_report_never_says_it_would_push_a_feedstock_it_would_not_push(
    tree: Any, names: NameSources
) -> None:
    """The bucket a feedstock needing no change lands in has to be one it can
    leave, and AUTOMERGE says "pushed + labeled" of a commit never made.
    """
    run = run_scan(
        GitHub(run=FakeGitHub(pulls=[pull()])),
        tree,
        ["demo"],
        names,
        fetch=fetcher(previous=PREVIOUS_SDIST),
    )

    out = render_summary(run, descriptions=SCAN_DESCRIPTIONS, color=False)

    assert "LABELED (1)" in out
    assert "would label automerge" in out
    assert "push" not in out
    assert "AUTOMERGE" not in out


def test_the_run_record_names_the_command_and_when(
    tree: Any, names: NameSources
) -> None:
    run = run_scan(
        GitHub(run=FakeGitHub(pulls=[])),
        tree,
        ["demo"],
        names,
        command="swage scan --feedstock demo",
    )

    assert run.command == "swage scan --feedstock demo"
    assert run.started
    assert run.schema_version == SCHEMA_VERSION


def test_plan_at_renders_a_ref_with_no_pull_request(
    tree: Any, names: NameSources
) -> None:
    """The comparison design-v1.md 10 needs runs off `main`, not off a bot PR.

    The tools swage replaces act only on open bot pull requests, and a
    feedstock that still has one is usually blocked -- so their *published*
    output on the default branch is the larger and less biased sample.
    """
    runner = FakeGitHub(pulls=[])
    planned = plan_at(
        GitHub(run=runner),
        tree.for_feedstock("demo"),
        "main",
        RECIPE,
        names,
        fetch=fetcher(),
    )

    assert planned.rendered
    assert planned.recipe.text == RECIPE
    # It never asked whether a pull request existed, which is the point: this
    # feedstock has none and is still comparable. (This recipe sets its own
    # `python_min`, so the ref is not consulted either -- 55 of 60 noarch
    # recipes do not, and those read `.ci_support` at whatever ref they are
    # given, design-v1.md 3.5.)
    assert not any("/pulls" in " ".join(argv) for argv in runner.argvs)


def test_plan_at_without_a_previous_version_keeps_every_removal(
    tree: Any, names: NameSources
) -> None:
    """No previous metadata means no removal can be justified (design-v1.md 3.3.7).

    That is the safe direction by construction: a main-based rendering may add
    or change a line, and can never drop one it cannot account for -- which is
    what makes a diff against the published recipe readable as swage's opinion
    rather than as loss.
    """
    stale = recipe_text("2.0.0", URL, SHA256, RUN_MATCHING + "    - long-gone\n")
    planned = plan_at(
        GitHub(run=FakeGitHub(pulls=[])),
        tree.for_feedstock("demo"),
        "main",
        stale,
        names,
        fetch=fetcher(),
    )

    assert "long-gone" in planned.rendered
    assert not planned.dropped


# --- a feedstock swage does not read (design-v1.md 3.6.8) ----------------------


def _sdist_of(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in files.items():
            payload = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _declaring_sdist(top: str, configure: str, macro: str) -> bytes:
    return _sdist_of({f"{top}/configure.ac": configure, f"{top}/m4/netcdf.m4": macro})


MANUAL_CONFIG = """\
feedstock: demo
trust: auto
upstream:
  source: manual
  declares:
    - configure.ac
    - m4/netcdf.m4
  reason: demo states its dependencies through an m4 macro it defines itself.
"""

DECLARING = _declaring_sdist(
    "demo-2.0.0", "ACX_NETCDF\n", "AC_DEFUN([ACX_NETCDF], [])\n"
)
DECLARING_SAME = _declaring_sdist(
    "demo-1.0.0", "ACX_NETCDF\n", "AC_DEFUN([ACX_NETCDF], [])\n"
)
DECLARING_MOVED = _declaring_sdist(
    "demo-1.0.0", "ACX_NETCDF\n", "AC_DEFUN([ACX_NETCDF], [# was different])\n"
)


@pytest.fixture
def manual_tree(config_root: Path) -> Any:
    (config_root / "feedstocks" / "demo.yaml").write_text(
        MANUAL_CONFIG, encoding="utf-8"
    )
    return load_config(config_root)


def _manual_recipe(version: str, url: str, payload: bytes) -> str:
    return recipe_text(version, url, hashlib.sha256(payload).hexdigest(), RUN_MATCHING)


def _manual_scan(
    manual_tree: Any,
    names: NameSources,
    previous: bytes | None,
    current: bytes = DECLARING,
) -> Any:
    files = {"recipe/recipe.yaml": _manual_recipe("2.0.0", URL, current)}
    runner = FakeGitHub(
        pulls=[pull()],
        files=files,
        base_recipe=(
            _manual_recipe("1.0.0", PREVIOUS_URL, previous)
            if previous is not None
            else _manual_recipe("1.0.0", PREVIOUS_URL, DECLARING_SAME)
        ),
    )
    archives = {"current": current}
    if previous is not None:
        archives["previous"] = previous
    return scan(runner, manual_tree, names, **archives)


def test_a_declaration_that_moved_is_reported(
    manual_tree: Any, names: NameSources
) -> None:
    """The honest form of "your dependencies may have changed".

    swage cannot say what an m4 macro means and does not try. Whether the file
    is the same one the recipe was last reconciled against needs no vocabulary
    at all, and it is the question a version bump actually raises.
    """
    record = _manual_scan(manual_tree, names, DECLARING_MOVED)

    assert record.outcome == "declaration-moved"
    assert "m4/netcdf.m4 changed from 1.0.0 to 2.0.0" in record.reason
    assert record.upstream is not None
    assert record.upstream.declared_in == "configure.ac + m4/netcdf.m4"
    # The release the comparison was against, which the detail names and
    # nothing else in the record used to carry.
    assert record.upstream.previous == "1.0.0"


def test_a_declaration_that_did_not_move_says_it_was_compared(
    manual_tree: Any, names: NameSources
) -> None:
    """Quiet is not the same as silent about the check.

    This is the answer a maintainer of one of these feedstocks actually wants
    out of a bump -- the files upstream declares in are the same ones in both
    releases, so the version is all that moved. Printing only the config's
    reason left that unsaid, and left a checked bump reading exactly like one
    swage could not check.
    """
    record = _manual_scan(manual_tree, names, DECLARING_SAME)

    assert record.outcome == "not-read"
    assert record.reason == (
        "configure.ac, m4/netcdf.m4 are unchanged from 1.0.0 to 2.0.0"
    )
    assert "demo states its dependencies" in record.stopped


def test_a_previous_release_swage_cannot_read_leaves_it_unread(
    manual_tree: Any, names: NameSources
) -> None:
    """A missing comparison must not manufacture a finding.

    The same direction every other unclassifiable case falls in: not knowing
    whether the declaration moved is not evidence that it did.
    """
    record = _manual_scan(manual_tree, names, None)

    assert record.outcome == "not-read"
    assert record.reason.startswith(
        "configure.ac, m4/netcdf.m4 could not be read out of both releases"
    )


def test_a_declaration_that_moved_carries_the_diff(
    manual_tree: Any, names: NameSources
) -> None:
    """What changed, not just which file changed.

    swage held both releases' copies of the file to answer the question at
    all, so the comparison is free -- and on a feedstock with no reader it is
    the only thing swage can say about the release. The two sides are labeled
    with the releases, since the summary prints this into a terminal where
    nothing else says which is which.
    """
    record = _manual_scan(manual_tree, names, DECLARING_MOVED)

    assert record.declaration_diff.startswith(
        "--- 1.0.0/m4/netcdf.m4\n+++ 2.0.0/m4/netcdf.m4\n"
    )
    assert "-AC_DEFUN([ACX_NETCDF], [# was different])" in record.declaration_diff
    assert "+AC_DEFUN([ACX_NETCDF], [])" in record.declaration_diff


def test_a_declared_file_the_release_dropped_is_a_moved_declaration(
    manual_tree: Any, names: NameSources
) -> None:
    """zstash 1.6.1 replaced its setup.py with a pyproject.toml.

    The file config points at being gone is the declaration moving, so it
    gets that answer rather than stopping the feedstock as a failure.
    """
    record = _manual_scan(
        manual_tree,
        names,
        DECLARING_SAME,
        current=_sdist_of({"demo-2.0.0/configure.ac": "ACX_NETCDF\n"}),
    )

    assert record.outcome == "declaration-moved"
    assert record.reason.startswith("m4/netcdf.m4 is not in the 2.0.0 archive")
    assert "demo states its dependencies" in record.stopped
    assert record.declaration_diff == "# m4/netcdf.m4: not in 2.0.0\n"


def test_a_declared_file_missing_from_both_releases_is_still_named(
    manual_tree: Any, names: NameSources
) -> None:
    """Nothing changed between the releases, but config is still wrong."""
    gone = _sdist_of({"demo-2.0.0/configure.ac": "ACX_NETCDF\n"})
    record = _manual_scan(manual_tree, names, gone, current=gone)

    assert record.outcome == "declaration-moved"
    assert record.reason.startswith("m4/netcdf.m4 is not in the 2.0.0 archive")
    assert record.declaration_diff == ""


def test_a_declaration_that_did_not_move_carries_no_diff(
    manual_tree: Any, names: NameSources
) -> None:
    record = _manual_scan(manual_tree, names, DECLARING_SAME)

    assert record.declaration_diff == ""


def test_a_feedstock_swage_does_not_read_never_proposes_a_line(
    manual_tree: Any, names: NameSources
) -> None:
    """The point of stopping. An empty declaration would report every line of
    a real recipe as coming from nowhere, which is worse than saying plainly
    that swage does not read this."""
    record = _manual_scan(manual_tree, names, DECLARING_MOVED)

    assert record.sections == ()
    assert record.pushed == ""
    assert record.rendered_recipe == ""


def test_the_trust_list_is_a_layer_only_where_it_decided_something(
    write_tree: WriteTree,
) -> None:
    """`run.json` says which files had a hand in a plan, and this is one.

    Only for the feedstocks it names, though. The file lists a few hundred of
    them, and recording it against the rest would say it decided something
    about every feedstock in the fleet.
    """
    root = write_tree(
        {
            "defaults.yaml": "trust: propose\nrecipe_owned:\n  names: [python]\n",
            "trust.yaml": (
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    tree = load_config(root)
    listed = config_layers(tree, "demo-widget", tree.for_feedstock("demo-widget"))
    rest = config_layers(tree, "demo-gadget", tree.for_feedstock("demo-gadget"))
    assert listed == ("config/trust.yaml", "config/defaults.yaml")
    assert rest == ("config/defaults.yaml",)
