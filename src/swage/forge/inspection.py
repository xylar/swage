"""Set the bot's `bot.inspection` to `hint` (DESIGN.md §5.3, §9.8).

Under `update` the autotick bot rewrites the requirement lines swage
reconciles, from the recipe rattler-build generates for the release; under
`hint` it lists the same differences in its pull request's description. The
switch is one line of `conda-forge.yml`, edited as text so nothing else in the
file moves, and checked by parsing the file on both sides of the edit.

The spellings from before the bot dropped grayskull are switched as well
(DESIGN.md §16): the bot still reads them as `update` or `hint`, but the
linter refuses them, and a pull request branched before conda-forge rewrote
them still carries them.

A person who puts `update` back has decided, and swage does not argue: the
file's own history says whether swage has made the switch before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import yaml

from .checks import CONDA_FORGE_YML
from .errors import NotFound
from .github import GitHub

__all__ = [
    "HINT",
    "RETIRED",
    "SWITCH_SUBJECT",
    "UPDATES",
    "Inspection",
    "plan_inspection",
    "switched",
]

HINT = "hint"
#: The values under which the bot rewrites the requirements: `update`, and
#: the spellings it reads as `update`.
UPDATES = ("update", "update-grayskull", "update-all")
#: The spellings the bot reads as `hint` and the linter refuses.
RETIRED = ("hint-grayskull", "hint-all")

#: The subject of the commit that makes the switch, fixed so the file's
#: history can be searched for it.
SWITCH_SUBJECT = f"Set bot.inspection to {HINT}"
#: The subjects the history search finds: this one, and the one the same
#: commit had while the bot read grayskull.
_SUBJECTS = (SWITCH_SUBJECT, "Switch the bot from update-grayskull to hint-grayskull")

#: The one line the switch edits. Anything else saying one of these values is
#: left for a person. Longest first, so no value matches as another's prefix.
_VALUES = "|".join(re.escape(v) for v in sorted((*UPDATES, *RETIRED), key=len)[::-1])
_LINE = re.compile(
    rf"^(?P<lead>[ \t]+inspection:[ \t]*)['\"]?(?:{_VALUES})['\"]?"
    r"(?P<tail>[ \t]*(?:#.*)?)$",
    re.MULTILINE,
)


def uneditable(was: str) -> str:
    """Said where the file says ``was`` in a shape swage does not edit."""
    return (
        f"{CONDA_FORGE_YML} says {was} in a form swage does not edit -- "
        f"set bot.inspection to {HINT} by hand"
    )


def reverted(sha: str, was: str) -> str:
    """Said where a person has put back what swage switched."""
    return (
        f"{CONDA_FORGE_YML} is back on {was} since swage switched it in "
        f"{sha[:7]}, so swage leaves it there"
    )


@dataclass(frozen=True)
class Inspection:
    """What becomes of `conda-forge.yml` on one pull request."""

    #: The file as swage would write it, or None where it writes nothing.
    text: str | None = None
    #: What `bot.inspection` said, where swage switches it.
    was: str = ""
    #: Why a file swage would switch is left as it is.
    note: str = ""


def switched(text: str) -> str | None:
    """``text`` with `bot.inspection` set to `hint`, or None where it says
    neither `update` nor a retired spelling there.

    Raises ValueError where it does, in a shape the one-line edit cannot be
    shown to change and nothing else.
    """
    was = _inspection(text)
    if was not in (*UPDATES, *RETIRED):
        return None
    matches = list(_LINE.finditer(text))
    if len(matches) != 1:
        raise ValueError(uneditable(was))
    match = matches[0]
    edited = (
        f"{text[: match.start()]}{match['lead']}{HINT}{match['tail']}"
        f"{text[match.end() :]}"
    )
    before = yaml.safe_load(text)
    after = yaml.safe_load(edited)
    before["bot"]["inspection"] = HINT
    if after != before:
        raise ValueError(uneditable(was))
    return edited


def plan_inspection(
    github: GitHub,
    repo: str,
    ref: str,
    text: str | None = None,
    *,
    update: bool = True,
) -> Inspection:
    """Whether to switch `conda-forge.yml` at ``ref``, and to what: a pull
    request's head, or a checkout's.

    ``text`` is the file where swage is already rewriting it, which is a
    conversion (v1 §7.1); otherwise it is read at ``ref``. ``update`` is
    whether config switches this feedstock from `update`; a retired spelling
    is switched either way.
    """
    if text is None:
        try:
            text = github.file(repo, CONDA_FORGE_YML, ref)
        except NotFound:
            return Inspection()
    was = _inspection(text)
    if was not in (*RETIRED, *(UPDATES if update else ())):
        return Inspection()
    try:
        edited = switched(text)
    except ValueError as exc:
        return Inspection(note=str(exc))
    if edited is None:
        return Inspection()
    # Only `update` is a decision somebody can have made against the switch;
    # a retired spelling of `hint` already says what the switch would.
    if was in UPDATES:
        earlier = _earlier_switch(github, repo, ref)
        if earlier is not None:
            return Inspection(note=reverted(earlier, was))
    return Inspection(text=edited, was=was)


def _inspection(text: str) -> Any:
    """`bot.inspection`, or None where the file does not say."""
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    bot = loaded.get("bot") if isinstance(loaded, Mapping) else None
    return bot.get("inspection") if isinstance(bot, Mapping) else None


def _earlier_switch(github: GitHub, repo: str, ref: str) -> str | None:
    """The commit in which swage switched this file before, if it did.

    Read at ``ref``, whose history for a pull request's head is the default
    branch's plus the bot's. A switch on a pull request that closed unmerged
    is not in it, and is not one anybody undid.
    """
    history = github.paginated(
        f"repos/{repo}/commits",
        {"path": CONDA_FORGE_YML, "sha": ref},
    )
    for entry in history:
        commit = entry.get("commit") if isinstance(entry, Mapping) else None
        message = commit.get("message") if isinstance(commit, Mapping) else None
        if isinstance(message, str) and message.startswith(_SUBJECTS):
            return str(entry.get("sha", ""))
    return None
