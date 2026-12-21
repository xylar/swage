"""Every surface swage writes for a person, measured against DESIGN.md §3.2.

The corpus's recipes are planned twice each -- the recipe before the bump
and the one the tool swage replaces published -- and the terminal line, the
comments and the commit message each produces are held to their budgets. A
message that outgrows its budget fails here, where it is rendered, rather
than in review (§3.3). The corpus plans cleanly, so a finding's sentence is
measured where the checks are tested (`test_plan_findings.evaluate_gates`),
and `scripts/budgets.py` measures everything over recorded runs, which are
an input this test cannot ship.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from swage.cli.update import (
    LINTER_ASKS,
    NO_CHANGE,
    Edits,
    automerge_comment,
    constraints_comment,
    migration_comment,
    no_change_comment,
    refusal_comment,
    rerender_comment,
)
from swage.config import FeedstockConfig, load_config
from swage.forge import (
    commit_message,
    conversion_message,
    switch_message,
    upstream_location,
)
from swage.mapping import NameResolver
from swage.plan import (
    ExtraConstraint,
    Finding,
    Plan,
    RaisedFloor,
    decide,
    plan_recipe,
)
from swage.recipe import read_recipe
from swage.run import record
from swage.run.budgets import (
    COMMENT_BODY,
    COMMIT_BODY,
    COMMIT_SUBJECT,
    FINDING_SAID,
    TERMINAL_LINE,
    comment_body,
    commit_body,
    words,
)
from swage.upstream import RecipeUpstream

from .conftest import CONFIG_ROOT
from .test_plan_corpus import PYTHON_MIN, Case, _feedstock, _package_index

CORPUS = Path(__file__).resolve().parent / "corpus"


@dataclass(frozen=True)
class Planned:
    """One corpus recipe, planned, with what the pipeline would say of it."""

    name: str
    config: FeedstockConfig
    plan: Plan

    @property
    def release(self) -> str:
        upstream = self.plan.upstream.primary
        return f"{upstream.name} {upstream.version}"


def _planned() -> list[Planned]:
    tree = load_config(CONFIG_ROOT)
    found = []
    for family in ("airflow-providers", "google-cloud"):
        for directory in sorted((CORPUS / family).iterdir()):
            case = Case(directory.name, directory)
            upstream = case.upstream()
            feedstock = _feedstock(case, upstream)
            config = tree.for_feedstock(feedstock)
            for recipe_name in ("old_recipe.yaml", "recipe.yaml"):
                path = directory / recipe_name
                if not path.is_file():
                    continue
                recipe = read_recipe(path.read_text(encoding="utf-8"))
                resolver = NameResolver(
                    config.name_map, _package_index(recipe, tree, feedstock)
                )
                plan = plan_recipe(
                    recipe, RecipeUpstream.of(upstream), config, resolver, PYTHON_MIN
                )
                found.append(Planned(f"{case.name}/{recipe_name}", config, plan))
    return found


PLANNED = _planned()

#: A finding at the budget's edge, for the shapes a list changes: the comment
#: gains a sentence over it, and the terminal line names its subject.
AT_THE_EDGE = Finding(
    "unaccounted",
    "google-api-core >=1.34.1,!=2.0.*,!=2.1.*,!=2.2.*,!=2.3.*,!=2.4.*,<3.0.0",
    "`google-cloud-tasks`'s `run` requirements",
    " ".join(["word"] * FINDING_SAID),
)


def test_the_corpus_plans_cleanly() -> None:
    """Why the findings are measured elsewhere, stated so it stays true."""
    assert not any(planned.plan.findings for planned in PLANNED)


@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_the_terminal_line_fits(planned: Planned) -> None:
    plan = planned.plan
    for findings in ((), (AT_THE_EDGE, AT_THE_EDGE)):
        plan = replace(planned.plan, findings=findings)
        decision = decide(plan.findings, plan.unchanged, planned.config)
        made = record(
            planned.config.feedstock, decision.outcome, plan=plan, decision=decision
        )
        assert words(made.reason) <= TERMINAL_LINE, made.reason


#: Every kind of push the opening sentence distinguishes: a reconciliation
#: alone, conda-forge's conventions alone, both, and the longest of each.
_REPLACED = ("replaced `pkg-config` with `pkgconf`", LINTER_ASKS)
_MATRIX = (
    'added `"*"` to 12 python tests',
    "so they are also tested on the newest Python their dependencies allow",
)
EDITS = (
    Edits(),
    Edits(False, (_REPLACED,)),
    Edits(False, (_MATRIX,)),
    Edits(True, (_REPLACED, _MATRIX)),
    Edits(False, (_REPLACED, _MATRIX)),
)


@pytest.mark.parametrize("edits", EDITS)
@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_every_comment_on_a_push_fits_whatever_it_changed(
    planned: Planned, edits: Edits
) -> None:
    """The opening sentence, in every comment on a push, with the most each
    one carries beside it (DESIGN.md §9.8)."""
    declared_in = planned.plan.upstream.declared_in
    for trust in ("auto", "propose"):
        config = replace(planned.config, trust=trust)
        for switched in ("", "hint"):
            for rerender in (False, True):
                comment = refusal_comment(
                    planned.release,
                    (AT_THE_EDGE,),
                    config,
                    switched,
                    declared_in,
                    rerender=rerender,
                    edits=edits,
                )
                if not (switched and rerender):
                    # Both together run past the budget whatever the push
                    # changed, a reconciliation alone included; that is the
                    # rerender request's, not this sentence's.
                    assert words(comment_body(comment)) <= COMMENT_BODY, comment
    for switched in ("", "hint"):
        comment = automerge_comment(planned.release, declared_in, switched, edits=edits)
        assert words(comment_body(comment)) <= COMMENT_BODY, comment
        comment = rerender_comment(planned.release, declared_in, switched, edits)
        assert words(comment_body(comment)) <= COMMENT_BODY, comment


@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_the_comment_fits(planned: Planned) -> None:
    """Both comments, at both rungs, with and without a list or the `tools` clause."""
    for findings in ((), (AT_THE_EDGE,)):
        for trust in ("auto", "propose"):
            config = replace(planned.config, trust=trust)
            for rerender in (False, True):
                comment = refusal_comment(
                    planned.release, findings, config, rerender=rerender
                )
                assert words(comment_body(comment)) <= COMMENT_BODY, comment
        for added in ((), ("conda_build_tool", "conda_install_tool")):
            comment = migration_comment(planned.release, findings, added)
            assert words(comment_body(comment)) <= COMMENT_BODY, comment


@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_the_comment_carrying_the_switch_fits(planned: Planned) -> None:
    """Every comment the switch to `hint` adds a sentence to: beside a
    change, alone, at both rungs, with a list or without, and on a conversion.
    """
    declared_in = planned.plan.upstream.declared_in
    for findings in ((), (AT_THE_EDGE,)):
        for trust in ("auto", "propose"):
            config = replace(planned.config, trust=trust)
            for changed in (True, False):
                comment = refusal_comment(
                    planned.release, findings, config, "hint", declared_in, changed
                )
                assert words(comment_body(comment)) <= COMMENT_BODY, comment
        comment = migration_comment(
            planned.release,
            findings,
            ("conda_build_tool", "conda_install_tool"),
            "hint",
        )
        assert words(comment_body(comment)) <= COMMENT_BODY, comment
    for changed in (True, False):
        comment = automerge_comment(planned.release, declared_in, "hint", changed)
        assert words(comment_body(comment)) <= COMMENT_BODY, comment
    for switched in ("", "hint"):
        comment = rerender_comment(planned.release, declared_in, switched)
        assert words(comment_body(comment)) <= COMMENT_BODY, comment


@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_the_comment_recording_a_check_fits(planned: Planned) -> None:
    """All four no-change sentences, at both rungs, with and without the
    findings a matching recipe can still be held by, and the armed one."""
    declared_in = planned.plan.upstream.declared_in
    for outcome in sorted(NO_CHANGE):
        for trust in ("auto", "propose"):
            for findings in ((), (AT_THE_EDGE, AT_THE_EDGE)):
                config = replace(planned.config, trust=trust)
                comment = no_change_comment(
                    planned.release, declared_in, outcome, config, findings
                )
                assert words(comment_body(comment)) <= COMMENT_BODY, comment
    comment = automerge_comment(planned.release, declared_in)
    assert words(comment_body(comment)) <= COMMENT_BODY, comment


def test_the_comment_about_a_transcribed_extra_fits() -> None:
    """One entry and `dnspython`'s eight: the sentence is the same either way,
    because the argument does not repeat per entry."""
    entries = tuple(
        ExtraConstraint(f"{name} >=1", name, extra)
        for name, extra in (
            ("aioquic", "doq"),
            ("cryptography", "dnssec"),
            ("h2", "doh"),
            ("httpcore", "doh"),
            ("httpx", "doh"),
            ("idna", "idna"),
            ("trio", "trio"),
            ("wmi", "wmi"),
        )
    )
    for constraints in (entries[:1], entries):
        comment = constraints_comment(constraints)
        assert words(comment_body(comment)) <= COMMENT_BODY, comment


@pytest.mark.parametrize("planned", PLANNED, ids=lambda p: p.name)
def test_the_commit_message_fits(planned: Planned) -> None:
    """With and without a moved source version, which is a list, and a
    raised floor.
    """
    moved = "apache-airflow-task-sdk 1.3.0 to 1.3.1, which apache-airflow-core requires"
    raised = RaisedFloor("3.10", "3.12", ">=3.12,<4.0").committed
    for lines, floor in (((), ""), ((moved,), raised)):
        message = commit_message(
            planned.release,
            upstream_location(planned.plan.recipe, planned.config),
            lines,
            floor,
        )
        subject, _, body = message.partition("\n")
        assert len(subject) <= COMMIT_SUBJECT
        assert words(commit_body(message)) <= COMMIT_BODY, body


@pytest.mark.parametrize(
    ("was", "to"),
    [
        ("update-grayskull", "hint"),
        ("hint-grayskull", "hint"),
        ("update-grayskull", "update"),
    ],
)
def test_the_switch_message_fits(was: str, to: str) -> None:
    """Both reasons, each at its longest spelling."""
    message = switch_message(was, to)
    subject, _, _ = message.partition("\n")
    assert len(subject) <= COMMIT_SUBJECT
    assert words(commit_body(message)) <= COMMIT_BODY, commit_body(message)


def test_the_conversion_message_fits() -> None:
    """The lists are quoted from the recipe and the converter; the prose is budgeted."""
    message = conversion_message(
        ["conda_build_tool", "conda_install_tool"],
        ["The variable `tests_to_skip` is defined multiple times."],
        ["the `arm64` condition is not in the converted recipe\n  meta.yaml  - x"],
        ["win      9 lines  ->  9 if:/then: entries"],
    )
    subject, _, _ = message.partition("\n")
    assert len(subject) <= COMMIT_SUBJECT
    assert words(commit_body(message)) <= COMMIT_BODY, commit_body(message)


#: The longest sentence `findings._rechecks` puts before a config `reason`:
#: ``x overrules upstream's conflicting bounds --``, six words.
_RECHECK_PREFIX = 6


def _recheck_reasons() -> list[tuple[str, str]]:
    """Every config reason a `recheck` finding would publish, by feedstock."""
    tree = load_config(CONFIG_ROOT)
    found = []
    for feedstock in sorted(tree.feedstocks):
        config = tree.for_feedstock(feedstock)
        for key in ("temporary_constraints", "overruled_constraints"):
            for override in getattr(config, key).values():
                found.append((feedstock, override.reason))
        additions = config.add_requirements
        for entries in (
            *additions.every.values(),
            *(
                sections
                for output in additions.per_output.values()
                for sections in output.values()
            ),
        ):
            found.extend(
                (feedstock, entry.reason) for entry in entries if entry.temporary
            )
    return found


@pytest.mark.parametrize("feedstock,reason", _recheck_reasons(), ids=lambda x: x[:24])
def test_a_config_reason_fits_a_findings_sentence(feedstock: str, reason: str) -> None:
    """A `recheck` finding's sentence is the bound and the config's own words.

    The reason is written in `config/` by a person and published as it is,
    so the budget reaches it there; the reference sweep is where it was
    found to (`apache-beam`, `grpcio-gcp`).
    """
    assert words(reason) + _RECHECK_PREFIX <= FINDING_SAID, reason
