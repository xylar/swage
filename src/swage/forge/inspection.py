"""Set the bot's `bot.inspection` to `hint` (DESIGN.md §5.3, §9.8).

Under `update` the autotick bot rewrites the requirement lines swage
reconciles, from the recipe rattler-build generates for the release; under
`hint` it lists the same differences in its pull request's description. The
switch is one line of `conda-forge.yml`, edited as text so nothing else in the
file moves, and checked by parsing the file on both sides of the edit.

The spellings from before the bot dropped grayskull are rewritten as well
(DESIGN.md §16): the bot still reads them as `update` or `hint`, but the
linter refuses them, and a pull request branched before conda-forge rewrote
them still carries them. Where config does not switch the feedstock, the
same edit writes the value the bot reads them as.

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
    "UPDATE",
    "UPDATES",
    "Inspection",
    "plan_inspection",
    "switched",
    "target",
]

HINT = "hint"
UPDATE = "update"
#: The spellings the linter refuses, each with the value the bot reads it as
#: and conda-forge's cleanup rewrote it to.
RETIRED: Mapping[str, str] = {
    "update-grayskull": UPDATE,
    "update-all": UPDATE,
    "hint-grayskull": HINT,
    "hint-all": HINT,
}
#: The values under which the bot rewrites the requirements.
UPDATES = (UPDATE, *(old for old, new in RETIRED.items() if new == UPDATE))

#: The subject of the commit that makes the switch, fixed so the file's
#: history can be searched for it.
SWITCH_SUBJECT = f"Set bot.inspection to {HINT}"
#: The subjects the history search finds: this one, and the one the same
#: commit had while the bot read grayskull.
_SUBJECTS = (SWITCH_SUBJECT, "Switch the bot from update-grayskull to hint-grayskull")

#: The one line the switch edits. Anything else saying one of these values is
#: left for a person. Longest first, so no value matches as another's prefix.
_SWITCHED = frozenset((*UPDATES, *RETIRED))
_VALUES = "|".join(re.escape(v) for v in sorted(_SWITCHED, key=len, reverse=True))
_LINE = re.compile(
    rf"^(?P<lead>[ \t]+inspection:[ \t]*)['\"]?(?:{_VALUES})['\"]?"
    r"(?P<tail>[ \t]*(?:#.*)?)$",
    re.MULTILINE,
)


def uneditable(was: str, to: str = HINT) -> str:
    """Said where the file says ``was`` in a shape swage does not edit."""
    return (
        f"{CONDA_FORGE_YML} says {was} in a form swage does not edit -- "
        f"set bot.inspection to {to} by hand"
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
    #: What swage sets it to.
    to: str = ""
    #: Why a file swage would switch is left as it is.
    note: str = ""


def target(was: Any, update: bool) -> str | None:
    """What swage sets `bot.inspection` to where it says ``was``: `hint`
    where ``update``, config switching the feedstock, and it says `update`
    in any spelling; otherwise the value the bot reads a retired spelling as;
    otherwise None.
    """
    if update and was in UPDATES:
        return HINT
    return RETIRED.get(was) if isinstance(was, str) else None


def switched(text: str, to: str = HINT) -> str | None:
    """``text`` with `bot.inspection` set to ``to``, or None where it says
    neither `update` nor a retired spelling there.

    Raises ValueError where it does, in a shape the one-line edit cannot be
    shown to change and nothing else.
    """
    was = _inspection(text)
    if was not in _SWITCHED:
        return None
    matches = list(_LINE.finditer(text))
    if len(matches) != 1:
        raise ValueError(uneditable(was, to))
    match = matches[0]
    edited = (
        f"{text[: match.start()]}{match['lead']}{to}{match['tail']}"
        f"{text[match.end() :]}"
    )
    before = yaml.safe_load(text)
    after = yaml.safe_load(edited)
    before["bot"]["inspection"] = to
    if after != before:
        raise ValueError(uneditable(was, to))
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
    is rewritten either way.
    """
    if text is None:
        try:
            text = github.file(repo, CONDA_FORGE_YML, ref)
        except NotFound:
            return Inspection()
    was = _inspection(text)
    to = target(was, update)
    if to is None:
        return Inspection()
    try:
        edited = switched(text, to)
    except ValueError as exc:
        return Inspection(note=str(exc))
    if edited is None:
        return Inspection()
    # Only `update` is a decision somebody can have made against the switch;
    # a retired spelling rewritten to what the bot reads it as decides nothing.
    if to != RETIRED.get(was):
        earlier = _earlier_switch(github, repo, ref)
        if earlier is not None:
            return Inspection(note=reverted(earlier, was))
    return Inspection(text=edited, was=was, to=to)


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
