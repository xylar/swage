"""Clone a pull request's branch and push a commit to it (v1 §3.5, §5.1;
DESIGN.md §10), or commit to a local checkout and push nothing (§12.1).

The branch is on the bot's fork, so the clone target is `pull.head_repo` and the
push names `pull.head_ref` explicitly. The clone is per run and never reused,
and its head is checked against the SHA the plan was computed from. Nothing here
decides whether to push (v1 §5.4).
"""

from __future__ import annotations

import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from swage.cache import cache_root

from .discover import BotPullRequest
from .errors import ForgeError
from .github import Runner, run_gh
from .inspection import HINT, SWITCH_SUBJECT, UPDATES

__all__ = [
    "COMMIT_SUBJECT",
    "CONVERSION_SUBJECT",
    "CO_AUTHOR",
    "Commit",
    "Git",
    "Pushed",
    "commit_message",
    "conversion_message",
    "switch_message",
]

#: The subject swage writes on every recipe commit, fixed so it can be searched
#: for across several hundred repositories.
COMMIT_SUBJECT = "Reconcile recipe dependencies with upstream metadata"

#: The subject on the conversion commit, fixed for the same reason, in words a
#: feedstock's readers know.
CONVERSION_SUBJECT = "Convert the recipe to the new format"

#: swage claims co-authorship rather than authorship: the commit is authored by
#: whoever ran swage, and a feedstock's `git log` still says which commits a
#: tool wrote.
CO_AUTHOR = "Co-Authored-By: swage <noreply@github.com>"

#: Where git conventionally wraps a commit body. The metadata source is not
#: wrapped, because a URL broken across lines is one nobody can paste.
WIDTH = 72

#: Where clones live under the run directory, so the tree swage pushed is
#: still on disk beside the record of why it pushed it.
CLONES = "clones"


@dataclass(frozen=True)
class Commit:
    """One commit for a pull request's branch: what each path becomes, None
    deleting it, and the message.
    """

    message: str
    files: Mapping[str, str | None]
    #: Old path to new, moved by `git mv` before ``files`` is written, so the
    #: bytes are kept exactly and the diff shows a rename.
    renames: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Pushed:
    """What a push left behind, for the record and for a human to look at."""

    #: The commit swage created, which is the new head of the pull request.
    #: `swage status` needs it to tell its own commit from a later bot one.
    sha: str
    path: Path


def commit_message(
    release: str,
    source: str,
    moved: Sequence[str] = (),
    floor: str = "",
    replaced: Sequence[str] = (),
) -> str:
    """The commit swage writes to a feedstock, whole (DESIGN.md §3.1).

    The body says which release was read and out of which file, and nothing
    about the findings, which go in the comment. The source gets a line to
    itself because it cannot be wrapped. ``moved`` is what a source-version
    correction changed (v1 §3.6.5), one line each. ``floor`` says what
    changed about the python floor, in `python_min` or `build.skip`
    (DESIGN.md §16). ``replaced`` is each deprecated package renamed
    (DESIGN.md §9.6).
    """
    lead = textwrap.fill(
        f"Written by swage from {release}, whose metadata was read from:",
        WIDTH,
        break_long_words=False,
        break_on_hyphens=False,
    )
    body = [f"{lead}\n{source}"]
    if floor:
        body.append(
            textwrap.fill(floor, WIDTH, break_long_words=False, break_on_hyphens=False)
        )
    if moved:
        body.append(
            "Also moves a source version the bot does not bump:\n" + _listed(moved)
        )
    if replaced:
        body.append("Also replaces:\n" + _listed(replaced))
    joined = "\n\n".join(body)
    return f"{COMMIT_SUBJECT}\n\n{joined}\n\n{CO_AUTHOR}\n"


def conversion_message(
    settings: Sequence[str],
    concerns: Sequence[str],
    damage: Sequence[str] = (),
    conditions: Sequence[str] = (),
    renames: Mapping[str, str] | None = None,
) -> str:
    """The commit that converts a recipe, whole (v1 §7.1; DESIGN.md §3.1).

    Separate from the reconciliation commit, so the dependency edit is
    visible. The body names the tool, what else changed, what swage found
    wrong, what the converter could not carry, and the ledger of conditions;
    ``damage`` comes first and keeps its own line breaks. ``renames`` is the
    commit's own, old path to new.
    """
    body = [
        textwrap.fill(
            "Converted from the old recipe format by conda-recipe-manager. "
            "The whole file is rewritten, so there is no useful diff to read "
            "here. The dependency changes are in the commit after this one, "
            "where they can be reviewed line by line.",
            WIDTH,
        )
    ]
    if settings:
        body.append(
            textwrap.fill(
                "conda-forge.yml gains "
                + ", ".join(settings)
                + "; without them conda-forge would go on building this "
                "feedstock the old way.",
                WIDTH,
            )
        )
    for old, new in (renames or {}).items():
        body.append(
            textwrap.fill(
                f"{old} is renamed {new}, which is the name rattler-build looks for.",
                WIDTH,
                break_on_hyphens=False,
            )
        )
    if damage:
        body.append(
            "The conversion is wrong here, and has to be fixed before this is "
            "merged:\n" + _listed(damage)
        )
    if concerns:
        body.append("The converter could not carry these over:\n" + _listed(concerns))
    if conditions:
        body.append(
            "What became of each condition the old recipe stated:\n"
            + "\n".join(f"  {row}" for row in conditions)
        )
    joined = "\n\n".join(body)
    return f"{CONVERSION_SUBJECT}\n\n{joined}\n\n{CO_AUTHOR}\n"


def switch_message(was: str) -> str:
    """The commit that sets `bot.inspection` to `hint`, whole (DESIGN.md
    §3.1, §5.3), where it said ``was``.

    Its own commit, so the reason travels with the line it is about. Written
    for a maintainer who has never heard of swage.
    """
    if was in UPDATES:
        reason = (
            "swage keeps this recipe's requirements in step with what upstream "
            f"declares. With inspection set to {was}, the bot rewrites the same "
            "lines from the recipe rattler-build generates for the release, "
            f"which can undo that. Set to {HINT}, it lists the differences in "
            "the description of its pull request instead of committing them."
        )
    else:
        reason = (
            f"conda-forge's linter no longer accepts {was}, which the bot now "
            f"reads as {HINT}: it lists the differences it finds in the "
            "description of its pull request without committing them."
        )
    body = textwrap.fill(
        reason,
        WIDTH,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return f"{SWITCH_SUBJECT}\n\n{body}\n\n{CO_AUTHOR}\n"


def _listed(items: Sequence[str]) -> str:
    """Sentences as a bulleted list, keeping any line breaks of their own: the
    lines quoted out of a recipe are never wrapped.
    """
    rendered = []
    for item in items:
        sentence, _, quoted = item.partition("\n")
        rendered.append(
            textwrap.fill(
                sentence,
                WIDTH,
                initial_indent="  - ",
                subsequent_indent="    ",
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
        rendered.extend(f"  {line}" for line in quoted.splitlines())
    return "\n".join(rendered)


class Git:
    """Clone, commit and push, through the same injectable runner as GitHub."""

    def __init__(self, run: Runner = run_gh, root: Path | None = None) -> None:
        self._run = run
        self._root = root if root is not None else cache_root() / CLONES

    def push(self, pull: BotPullRequest, commits: Sequence[Commit]) -> Pushed:
        """Put ``commits`` on ``pull``'s branch in order, and push them.

        One clone and one push, however many commits: the first push moves
        the branch, and a second clone would find a head that no longer
        matches what swage planned against (v1 §7.1).
        """
        directory = self._clone(pull)
        for commit in commits:
            self._commit(directory, commit)
        # Never `--force`: swage adds commits to somebody's branch and has no
        # business rewriting what is already on it.
        self._git(directory, "push", "origin", f"HEAD:{pull.head_ref}")
        sha = self._git(directory, "rev-parse", "HEAD").strip()
        return Pushed(sha=sha, path=directory)

    def commit(self, directory: Path, commits: Sequence[Commit]) -> tuple[str, ...]:
        """Put ``commits`` on whatever branch ``directory`` has checked out, in
        order, and push nothing (DESIGN.md §12.1). Answers with each commit's
        sha.
        """
        shas = []
        for commit in commits:
            self._commit(directory, commit)
            shas.append(self._git(directory, "rev-parse", "HEAD").strip())
        return tuple(shas)

    def _commit(self, directory: Path, commit: Commit) -> None:
        for old, new in commit.renames.items():
            self._git(directory, "mv", "--", old, new)
        for path, text in commit.files.items():
            if text is None:
                (directory / path).unlink()
            else:
                (directory / path).write_text(text, encoding="utf-8")
        self._git(directory, "add", "--all", "--", *commit.files)
        self._git(directory, "commit", "--message", commit.message)

    def _clone(self, pull: BotPullRequest) -> Path:
        if not pull.head_repo:
            raise ForgeError(
                f"{pull.feedstock}#{pull.number}: the pull request's head "
                "repository no longer exists, so there is no branch to push to"
            )
        self._root.mkdir(parents=True, exist_ok=True)
        directory = self._root / f"{pull.feedstock}-{pull.number}"
        # Through `gh` rather than `git clone`, so the remote is built with the
        # maintainer's own protocol and credentials.
        self._run(
            [
                "gh",
                "repo",
                "clone",
                pull.head_repo,
                str(directory),
                "--",
                "--branch",
                pull.head_ref,
                "--single-branch",
                "--depth",
                "1",
            ]
        )
        head = self._git(directory, "rev-parse", "HEAD").strip()
        if head != pull.head_sha:
            raise ForgeError(
                f"{pull.feedstock}#{pull.number}: {pull.head_ref} is at {head}, "
                f"but swage planned against {pull.head_sha}\n"
                "  the bot pushed while swage was reading -- rerun to plan "
                "against the new commit"
            )
        return directory

    def _git(self, directory: Path, *argv: str) -> str:
        """One git call, addressed by `-C` so the runner needs no cwd, which is what
        lets git and `gh` share `Runner`.
        """
        return self._run(["git", "-C", str(directory), *argv])
