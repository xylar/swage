"""Tests for setting `bot.inspection` to `hint` (DESIGN.md §5.3, §9.8).

The edit is one line of a file other people wrote, so what is pinned here is
that nothing else in it moves, and that a shape the edit cannot be shown to
handle is left for a person rather than guessed at.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence

import pytest

from swage.forge import (
    RETIRED,
    SWITCH_SUBJECT,
    UPDATES,
    GitHub,
    NotFound,
    plan_inspection,
)
from swage.forge.inspection import switched, target, uneditable

HEAD = "caf01ea7e0d0cf996fa2e28b224a1977652395fc"

#: A feedstock's `conda-forge.yml` as conda-forge's cleanup left it.
FLEET = "bot:\n  inspection: update\nconda_build:\n  pkg_format: '2'\n"
#: The same, on a branch cut before the cleanup reached it.
STALE = "bot:\n  inspection: hint-grayskull\nconda_build:\n  pkg_format: '2'\n"


@pytest.mark.parametrize("was", [*UPDATES, *RETIRED])
def test_the_one_line_is_switched_and_nothing_else_moves(was: str) -> None:
    text = FLEET.replace("update", was)
    assert (
        switched(text) == "bot:\n  inspection: hint\nconda_build:\n  pkg_format: '2'\n"
    )


@pytest.mark.parametrize(
    ("was", "update", "to"),
    [
        ("update", True, "hint"),
        ("update-grayskull", True, "hint"),
        ("update-all", True, "hint"),
        ("hint-grayskull", True, "hint"),
        ("hint-all", False, "hint"),
        ("update-grayskull", False, "update"),
        ("update-all", False, "update"),
        ("update", False, None),
        ("hint", True, None),
        ("disabled", True, None),
        (None, True, None),
        ({"nested": "update"}, True, None),
    ],
)
def test_the_value_written_is_hint_where_config_asks_and_the_stem_otherwise(
    was: object, update: bool, to: str | None
) -> None:
    assert target(was, update) == to


def test_a_trailing_comment_and_space_survive() -> None:
    text = "bot:\n  automerge: true\n  inspection: update  # see #12 \n"
    assert switched(text) == text.replace("update", "hint")


def test_a_quoted_value_loses_its_quotes() -> None:
    assert switched("bot:\n  inspection: 'hint-grayskull'\n") == (
        "bot:\n  inspection: hint\n"
    )


@pytest.mark.parametrize(
    "text",
    [
        "bot:\n  inspection: hint\n",
        "bot:\n  inspection: disabled\n",
        "bot:\n  automerge: true\n",
        "conda_build:\n  pkg_format: '2'\n",
        "",
        "{not yaml",
    ],
)
def test_a_file_with_nothing_to_switch_is_left_alone(text: str) -> None:
    assert switched(text) is None


def test_a_shape_the_line_edit_cannot_reach_is_left_for_a_person() -> None:
    """Flow style parses to the same setting and has no line to edit."""
    with pytest.raises(ValueError, match="does not edit"):
        switched("bot: {inspection: update}\n")


def test_an_edit_that_would_move_another_setting_is_refused() -> None:
    """The same words under another key are not the setting."""
    text = "bot:\n  inspection: update\nother:\n  inspection: hint-grayskull\n"
    with pytest.raises(ValueError, match="does not edit"):
        switched(text)


class Reads:
    """`conda-forge.yml` at the pull request's head, and its history."""

    def __init__(self, text: str | None, history: Sequence[str] = ()) -> None:
        self.text = text
        self.history = list(history)
        self.paths: list[str] = []

    def __call__(self, argv: Sequence[str]) -> str:
        assert argv[argv.index("--method") + 1] == "GET"
        path = next(part for part in argv if "/" in part and not part.startswith("-"))
        self.paths.append(path)
        if path.endswith("/commits"):
            assert "sha=" + HEAD in argv
            return json.dumps(
                [[{"sha": "ab" * 20, "commit": {"message": m}} for m in self.history]]
            )
        assert "ref=" + HEAD in argv, "read at the pull request's head"
        if self.text is None:
            raise NotFound("gh: Not Found (HTTP 404)")
        content = base64.b64encode(self.text.encode()).decode()
        return json.dumps({"encoding": "base64", "content": content})


#: The pull request's head, or a checkout's: the read is the same.
REPO = "conda-forge/demo-feedstock"


def test_the_switch_is_planned_from_the_file_at_the_head() -> None:
    reads = Reads(FLEET, history=["Update conda-forge.yml\n"])
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert planned.text == FLEET.replace("update", "hint")
    assert planned.was == "update"
    assert planned.note == ""


def test_a_feedstock_with_no_file_has_nothing_to_switch() -> None:
    reads = Reads(None)
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert planned.text is None and planned.note == ""


def test_the_history_is_read_only_where_there_is_something_to_switch() -> None:
    reads = Reads("bot:\n  inspection: hint\n")
    plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert not any(path.endswith("/commits") for path in reads.paths)


@pytest.mark.parametrize(
    "subject",
    [SWITCH_SUBJECT, "Switch the bot from update-grayskull to hint-grayskull"],
)
def test_a_switch_already_undone_once_is_not_made_again(subject: str) -> None:
    """Either subject is swage's: the one it writes, and the one it wrote while
    the bot read grayskull."""
    reads = Reads(FLEET, history=["Revert something", f"{subject}\n\nbody"])
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert planned.text is None
    assert "back on update since swage switched it in abababa" in planned.note


def test_a_retired_spelling_is_switched_whatever_the_history_says() -> None:
    """Nobody chose `hint-grayskull` over `hint`: the linter refuses it, and
    the bot reads it as `hint`."""
    reads = Reads(STALE, history=[f"{SWITCH_SUBJECT}\n"])
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert planned.text == STALE.replace("hint-grayskull", "hint")
    assert planned.was == "hint-grayskull"
    assert not any(path.endswith("/commits") for path in reads.paths)


def test_update_is_left_where_config_does_not_switch_the_feedstock() -> None:
    reads = Reads(FLEET)
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD, update=False)
    assert planned.text is None and planned.note == ""


def test_a_retired_spelling_is_switched_where_config_says_nothing() -> None:
    reads = Reads(STALE)
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD, update=False)
    assert planned.text == STALE.replace("hint-grayskull", "hint")


def test_a_retired_update_is_respelled_where_config_says_nothing() -> None:
    """`update` is what the bot reads it as, so nothing anybody chose moves,
    and there is no history to consult."""
    text = FLEET.replace("update", "update-grayskull")
    reads = Reads(text, history=[f"{SWITCH_SUBJECT}\n"])
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD, update=False)
    assert planned.text == FLEET
    assert (planned.was, planned.to) == ("update-grayskull", "update")
    assert not any(path.endswith("/commits") for path in reads.paths)


def test_an_uneditable_file_says_so_rather_than_failing() -> None:
    reads = Reads("bot: {inspection: update}\n")
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD)
    assert planned.text is None
    assert planned.note == uneditable("update")


def test_a_conversion_s_text_is_switched_without_a_read() -> None:
    reads = Reads(None, history=[])
    planned = plan_inspection(GitHub(run=reads), REPO, HEAD, FLEET)
    assert planned.text is not None
    assert not any("/contents/" in path for path in reads.paths)
