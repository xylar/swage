"""`swage update`: `scan` plus writes (v1 §8, §5; DESIGN.md §9.8).

Everything up to the decision is the pipeline's (§12.2). What lives here is the
write: push, then label as the very next call (v1 §5.5), or push and comment
where a finding holds; the label alone where the recipe already matches and CI
is still running; nothing where the rung is `never`, a finding withholds, or
there is no window left to label into. Every one of those that read a release
and found the recipe already matching says so on the pull request, because the
check leaves no other trace. Writing is the default, and a dry run reaches the
same outcomes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from swage.config import ConfigTree, FeedstockConfig
from swage.forge import (
    CONDA_FORGE_YML,
    RECIPE_V1,
    BotPullRequest,
    Commit,
    Fetcher,
    ForgeError,
    Git,
    GitHub,
    Inspection,
    arm_automerge,
    commit_message,
    conversion_message,
    download,
    switch_message,
    upstream_location,
)
from swage.forge.feedstock import RECIPE_V0
from swage.lock import feedstock_lock
from swage.migrate import Migration
from swage.plan import (
    Decision,
    ExtraConstraint,
    Finding,
    Plan,
    TestMatrix,
    rung_sentence,
)
from swage.plan.prose import fenced
from swage.run import OUTCOMES, RUN_FILE, SCHEMA_VERSION, Run, condition_rows

from .pipeline import (
    Act,
    Acted,
    NameSources,
    consider_feedstock,
    do_nothing,
    failure_reason,
)

__all__ = [
    "ALL_DESCRIPTIONS",
    "DRY_RUN_BANNER",
    "DRY_RUN_DESCRIPTIONS",
    "NO_CHANGE",
    "RERENDER_REQUEST",
    "SWAGE_URL",
    "TRAILER",
    "UPDATE_DESCRIPTIONS",
    "Edits",
    "Reading",
    "already_read",
    "automerge_comment",
    "edits_of",
    "migration_comment",
    "no_change_comment",
    "planned_commits",
    "refusal_comment",
    "release_of",
    "rerender_comment",
    "run_update",
    "unread",
]

#: The line conda-forge's webservice answers by pushing a rerender, spelled as
#: conda-forge documents it (v1 §7.1).
RERENDER_REQUEST = "@conda-forge-admin, please rerender"

#: Why a push raising `build.skip` asks for one (DESIGN.md §16).
SKIP_RAISED = (
    "Its `build.skip` now leaves out a Python upstream dropped, which "
    "`.ci_support` keeps building until a rerender"
)

#: What the buckets mean for a run that wrote (v1 §9): the defaults.
UPDATE_DESCRIPTIONS: dict[str, str] = {}

#: Said above every bucket of a run that did not write, because most feedstocks
#: land in buckets whose wording does not say.
DRY_RUN_BANNER = "DRY RUN -- nothing was written; drop --dry-run to push"

#: And for a run that did not write: the same outcomes, subjunctive sentences
#: (v1 §8).
DRY_RUN_DESCRIPTIONS = {
    "automerge": "would push + label automerge -- drop `--dry-run` to do it",
    "rerendering": "would push and ask for a rerender -- drop `--dry-run` to do it",
    "labeled": "would label automerge -- drop `--dry-run` to do it",
}

#: What `unchanged` means on `update --all`, which also puts there every pull
#: request it did not read again (DESIGN.md §12.1).
ALL_DESCRIPTIONS = {
    "unchanged": "no open bot PR, or nothing new since swage read it",
}

#: The outcomes after which a pull request is read again at the same commit: a
#: failure may not recur, and a v0 feedstock waits for `--migrate`.
_READ_AGAIN = frozenset({"failed", "needs-migration"})

_HEADINGS = {outcome: heading.lower() for outcome, heading, _ in OUTCOMES}

#: Said where the push landed and the explanation did not.
NO_COMMENT = "pushed, but the comment explaining the verdict could not be left"

#: And where nothing was pushed, so the comment was the whole of the record.
NO_RECORD = "the comment recording the check could not be left"

SWAGE_URL = "https://github.com/xylar/swage"

#: Where swage argues that a run constraint and an extra are different things,
#: and what to do instead. Published, so it is a page a reader can open rather
#: than a key in a file they cannot.
RUN_CONSTRAINTS_URL = "https://xylar.github.io/swage/config/names/#run_constraints"


#: The one line every comment ends with (DESIGN.md §3.1).
TRAILER = (
    f"\n---\n\n*Posted automatically by [swage]({SWAGE_URL}) on @xylar's behalf.*\n"
)

#: The outcomes a pull request needing no change reaches, which is what the
#: comment's closing sentence is chosen by (DESIGN.md §9.8). `needs-review`
#: is among them: a recipe that already matches can still be held by a
#: question about the feedstock.
NO_CHANGE = frozenset({"ready-to-merge", "labeled", "awaiting-ci", "needs-review"})


def _setting(value: str) -> str:
    """The line the switch writes, as the comments name it."""
    return f"`bot.inspection: {value}`"


def _now_says(value: str) -> str:
    """The switch, said on the pull request that carries it (DESIGN.md §9.8).
    The reason is the commit's: a refusal with findings has five words to
    spare (§3.2).
    """
    return f"`conda-forge.yml` now says {_setting(value)}."


@dataclass(frozen=True)
class Edits:
    """What a push changed in the recipe, for the sentence a comment opens
    with (DESIGN.md §9.8): whether upstream's declaration moved anything, and
    each of conda-forge's conventions swage applied, as what it did and why.
    """

    reconciled: bool = True
    conventions: tuple[tuple[str, str], ...] = ()


def edits_of(plan: Plan) -> Edits:
    """``plan``'s edits. A push with no convention among them is said as a
    reconciliation, which covers one carrying only a conversion.
    """
    conventions = [
        (f"replaced {fenced(edit.was)} with {fenced(edit.now)}", LINTER_ASKS)
        for edit in (plan.correction.replaced if plan.correction else ())
    ]
    if plan.test_matrices:
        conventions.append(_completed(plan.test_matrices))
    return Edits(plan.reconciled or not conventions, tuple(conventions))


#: A push that only reconciled, which is how every comment was worded before
#: conventions were told apart.
RECONCILED = Edits()


#: Why a convention was applied, where conda-forge's linter states it.
LINTER_ASKS = "as conda-forge's linter asks"


def _completed(matrices: Sequence[TestMatrix]) -> tuple[str, str]:
    """What completing the python test matrices did, and why. Not
    `LINTER_ASKS`: the linter exempts a capped python and swage does not
    (DESIGN.md §16).
    """
    if len(matrices) > 1:
        return (
            f'added `"*"` to {len(matrices)} python tests',
            "so they are also tested on the newest Python their dependencies allow",
        )
    return (
        'added `"*"` to the python test',
        "so it is also tested on the newest Python its dependencies allow",
    )


def _updated(read: str, edits: Edits) -> str:
    """What swage changed in `recipe/recipe.yaml`: a comment's opening clause,
    without its full stop (DESIGN.md §9.8).
    """
    said = [f"{did}, {why}" for did, why in edits.conventions]
    if edits.reconciled:
        return ", and ".join(
            [f"swage updated `recipe/recipe.yaml` to match {read}", *said]
        )
    (did, why), *_ = edits.conventions
    return ", and ".join([f"swage {did} in `recipe/recipe.yaml`, {why}", *said[1:]])


def _claimed(read: str, edits: Edits) -> str:
    """`_updated` where a comment has no words to spare (DESIGN.md §3.2):
    the match is claimed only where it is the whole change, and the commit
    says the rest.
    """
    if edits.conventions:
        return "swage updated `recipe/recipe.yaml`"
    return f"swage updated `recipe/recipe.yaml` to match {read}"


def _matched(release: str, declared_in: str) -> str:
    """The lead of a comment on a pull request whose recipe already matched."""
    return (
        f"swage reconciled `recipe/recipe.yaml` against {_read(release, declared_in)}, "
        "and every requirement already matches."
    )


def refusal_comment(
    release: str,
    findings: Sequence[Finding],
    config: FeedstockConfig,
    switched: str = "",
    declared_in: str = "",
    changed: bool = True,
    rerender: bool = False,
    edits: Edits = RECONCILED,
) -> str:
    """What swage says on a pull request it pushed to and would not arm: the
    rung and the `said` halves, and the trailer (DESIGN.md §3.1, §11.3).
    ``switched`` is what a push carrying the switch set `bot.inspection` to,
    ``changed`` False one carrying only that, and ``rerender`` one raising
    `build.skip`, which asks for the rerender on a line of its own.
    ``edits`` says what the push changed.
    """
    # The rung says why the label is off; without one, say only that it is.
    # Both, and the closing line, said it three times in sixty words.
    rung = rung_sentence(config)
    label = f"{rung}." if rung else "The `automerge` label is not on it."
    if not changed:
        lead = f"{_matched(release, declared_in)} {_now_says(switched)} {label}"
    else:
        pushed = f"{_claimed(release, edits)} and pushed it."
        said = f" {_now_says(switched)}" if switched else ""
        lead = f"{pushed}{said} {label}"
    if findings:
        lead = (
            f"{lead} Still outstanding, none of them a problem with the change "
            f"itself:\n\n{_bullets(findings)}"
        )
    # The request alone: the longest refusal had five words to spare (§3.2),
    # and the commit message says why.
    request = f"\n\n{RERENDER_REQUEST}" if rerender else ""
    return (
        f"{lead}\n\n"
        "Nothing merges this pull request on its own: a maintainer merges it, "
        f"or adds the label.{request}\n{TRAILER}"
    )


def rerender_comment(
    release: str, declared_in: str, switched: str = "", edits: Edits = RECONCILED
) -> str:
    """What swage says on a pull request it pushed a raised `build.skip` to
    and would otherwise arm (DESIGN.md §16).

    conda-forge strips a label placed before the rerender's commit
    (docs/conda-forge.md), so this asks for the rerender instead, on a line
    of its own since the webservice reads it off the comment.
    """
    also = (
        f" It also set {_setting(switched)} in `conda-forge.yml`." if switched else ""
    )
    return (
        f"{_claimed(_read(release, declared_in), edits)}."
        f"{also} {SKIP_RAISED}, so the `automerge` label is left off until that "
        f"lands:\n\n{RERENDER_REQUEST}\n{TRAILER}"
    )


def no_change_comment(
    release: str,
    declared_in: str,
    outcome: str,
    config: FeedstockConfig,
    findings: Sequence[Finding] = (),
) -> str:
    """What swage says on a pull request it read and found nothing to change in
    (DESIGN.md §3.1, §9.8).

    The release and the file that declared it are named because the comment is
    the whole of the record: a maintainer merging on the strength of it has no
    commit to read. ``outcome`` says what is left to happen, and ``findings``
    are the questions the recipe carries whatever this release did -- published
    as their `said` halves, like a refusal's (§11.3).
    """
    if outcome == "needs-review":
        # swage does not read CI where a finding holds a feedstock (v1 §5.1),
        # so this is the one sentence that cannot say what CI did.
        tail = (
            "Nothing merges this pull request on its own: a maintainer merges "
            "it, or adds the label."
        )
    elif outcome == "ready-to-merge":
        tail = "CI has passed. A maintainer needs to merge this."
    elif outcome == "labeled":
        tail = "CI is still running, and swage set the `automerge` label."
    else:
        # Empty on `auto`, which reaches this sentence only where the label
        # failed to land -- there the rung is not what left it off.
        rung = rung_sentence(config)
        why = f"{rung}: a" if rung else "A"
        tail = f"CI is still running. {why} maintainer merges this, or adds the label."
    lead = f"{_matched(release, declared_in)} Nothing to change."
    if findings:
        lead = (
            f"{lead}\n\nStill outstanding, none of them a problem with this "
            f"pull request:\n\n{_bullets(findings)}"
        )
    return f"{lead}\n\n{tail}\n{TRAILER}"


def automerge_comment(
    release: str,
    declared_in: str,
    switched: str = "",
    changed: bool = True,
    edits: Edits = RECONCILED,
) -> str:
    """What swage says on a pull request it pushed to and armed (DESIGN.md
    §3.1). ``switched`` and ``changed`` are `refusal_comment`'s.

    The commit records what changed; this records that swage made it and that
    the merge is now conda-forge's to make.
    """
    if not changed:
        return (
            f"{_matched(release, declared_in)} It set {_setting(switched)} in "
            f"`conda-forge.yml`, and labeled the pull request for automatic "
            f"merging.\n{TRAILER}"
        )
    also = (
        f" It also set {_setting(switched)} in `conda-forge.yml`." if switched else ""
    )
    read = _read(release, declared_in)
    lead = _updated(read, edits)
    if not edits.conventions:
        pushed = f"{lead}, and labeled it for automatic merging."
    elif edits.reconciled:
        pushed = f"{lead}. It labeled the pull request for automatic merging."
    else:
        pushed = (
            f"{lead}, and labeled the pull request for automatic merging. "
            f"Every requirement already matches {read}."
        )
    return f"{pushed}{also}\n{TRAILER}"


def _read(release: str, declared_in: str) -> str:
    """The release, and the file that declared its dependencies: the half of
    the claim a reader can go and check.
    """
    return f"{release}, as declared in its `{declared_in}`" if declared_in else release


def constraints_comment(constraints: Sequence[ExtraConstraint]) -> str:
    """What swage says about `run_constrained` entries transcribed from
    upstream extras (DESIGN.md §9.7).

    Its own comment rather than a section of the others: it is about the
    recipe rather than about this release, it is the same every time until
    somebody changes the recipe, and swage posts it whatever else it did.
    The argument is one sentence and a link, because it is the same argument
    for every entry.
    """
    bullets = "\n".join(
        f"- {fenced(entry.name)}, under its {fenced(entry.extra)} extra"
        for entry in constraints
    )
    return (
        "swage noticed `run_constrained` entries that upstream declares only "
        f"under an extra:\n\n{bullets}\n\n"
        "A run constraint binds every environment holding the package, not "
        "the ones that asked for the extra. Publishing an extra as its own "
        f"output is the usual way to express it: {RUN_CONSTRAINTS_URL}\n"
        f"{TRAILER}"
    )


def _bullets(findings: Sequence[Finding]) -> str:
    """One bullet per finding, the `said` half only (DESIGN.md §11.3)."""
    return "\n".join(f"- {finding.said}" for finding in findings)


@dataclass(frozen=True)
class Reading:
    """An earlier update's reading of one pull request: when, and what it
    decided.
    """

    started: str
    outcome: str


def already_read(directories: Sequence[Path]) -> dict[tuple[str, int, str], Reading]:
    """Every pull request an earlier update read, keyed by feedstock, number
    and commit (DESIGN.md §12.1).

    Two commits per reading, the one swage read and the one it pushed, so a
    pull request whose tip is swage's own commit counts as read. Oldest run
    first, so the newest reading of a commit is the one kept. Only the runs
    this schema wrote and did not dry-run count: a v1 `swage update` without
    `--execute` wrote nothing, and nothing in its record says so.
    """
    readings: dict[tuple[str, int, str], Reading] = {}
    for directory in directories:
        run = _written(directory)
        if run is None:
            continue
        for item in run.feedstocks:
            if item.pull_request is None or item.outcome in _READ_AGAIN:
                continue
            for sha in (item.head, item.pushed):
                if sha:
                    key = (item.feedstock, item.pull_request, sha)
                    readings[key] = Reading(run.started, item.outcome)
    return readings


def _written(directory: Path) -> Run | None:
    """The update run in ``directory``, or None where it is anything else: a
    dry run, another command, a v1 record, or one that cannot be read.
    """
    try:
        payload = json.loads((directory / RUN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA_VERSION:
        return None
    command = payload.get("command")
    if not isinstance(command, str):
        return None
    if not command.startswith("swage update") or "--dry-run" in command.split():
        return None
    try:
        return Run.model_validate(payload)
    except ValidationError:
        return None


def unread(
    readings: Mapping[tuple[str, int, str], Reading],
) -> Callable[[BotPullRequest], str | None]:
    """The `skip` for `update --all`: why a pull request is left alone, or
    None where nothing has read it at its current commit.
    """

    def skip(pull: BotPullRequest) -> str | None:
        reading = readings.get((pull.feedstock, pull.number, pull.head_sha))
        if reading is None:
            return None
        outcome = _HEADINGS.get(reading.outcome, reading.outcome)
        return (
            f"read at {pull.head_sha[:7]} on {reading.started[:10]} ({outcome}), "
            "and nothing pushed since"
        )

    return skip


def run_update(
    github: GitHub,
    git: Git,
    tree: ConfigTree,
    feedstocks: Sequence[str],
    names: NameSources,
    write: bool = False,
    command: str = "swage update",
    fetch: Fetcher = download,
    progress: Callable[[str], None] | None = None,
    migrate: bool = False,
    skip: Callable[[BotPullRequest], str | None] | None = None,
    discovered: bool = False,
    waiting: Callable[[str], None] | None = None,
) -> Run:
    """Update every feedstock in ``feedstocks``, writing only if ``write``.
    ``migrate`` converts a v0 feedstock before reconciling it (v1 §7.1),
    ``skip`` leaves a pull request unread (DESIGN.md §12.1), and
    ``discovered`` says the names came from the team listing (`missing`).
    ``waiting`` is told of a feedstock another run is writing to.
    """
    started = datetime.now(UTC).isoformat(timespec="seconds")
    act = _writer(github, git) if write else do_nothing
    records = []
    for feedstock in feedstocks:
        if progress is not None:
            progress(feedstock)
        # Held from the read on, so a run that waited plans against what the
        # other one pushed (DESIGN.md §12.1). A dry run writes nothing to
        # race over.
        held = feedstock_lock(feedstock, waiting) if write else nullcontext()
        with held:
            records.append(
                consider_feedstock(
                    github,
                    tree,
                    feedstock,
                    names,
                    fetch,
                    act,
                    migrate,
                    skip,
                    discovered,
                )
            )
    return Run(command=command, started=started, feedstocks=tuple(records))


def migration_comment(
    release: str,
    findings: Sequence[Finding],
    forge_config_added: Sequence[str],
    switched: str = "",
) -> str:
    """What swage says on a pull request it converted, and asks of it.

    A conversion is pushed whatever the checks found and is never labeled
    (v1 §7). The rerender request is on a line of its own, since the
    webservice reads it off the comment.
    """
    # Folded into the clause about `conda-forge.yml`, and the count of commits
    # dropped for it: a sentence of its own puts the comment over §3.2's
    # budget, and the pull request lists the three.
    if forge_config_added:
        also = f" and {_setting(switched)}" if switched else ""
        tools = f", switched `conda-forge.yml` to rattler-build{also},"
    else:
        tools = f", set {_setting(switched)} in `conda-forge.yml`," if switched else ""
    commits = "" if switched else ", in two commits"
    found = (
        f" whatever the checks found:\n\n{_bullets(findings)}"
        if findings
        else ". The checks found nothing outstanding."
    )
    return (
        f"swage converted `recipe/meta.yaml` to `recipe/recipe.yaml`{tools} and "
        f"updated it to match {release}{commits}. A conversion is "
        f"reviewed by hand, so the `automerge` label is not added{found}\n"
        "\n"
        "A maintainer merges this, or adds the label. The new format needs a "
        "rerender:\n"
        "\n"
        f"{RERENDER_REQUEST}\n{TRAILER}"
    )


def _writer(github: GitHub, git: Git) -> Act:
    """The action an `update` that writes supplies, closed over its clients."""

    def write(
        config: FeedstockConfig,
        pull: BotPullRequest | None,
        plan: Plan,
        decision: Decision,
        migration: Migration | None,
        inspection: Inspection,
    ) -> Acted:
        # `update` selects pull requests, and only `apply` acts on a checkout.
        assert pull is not None
        release = release_of(plan)
        declared_in = plan.upstream.declared_in
        if not decision.pushes:
            if config.trust == "never":
                # The rung ends it: swage writes nothing to this feedstock, a
                # comment included (DESIGN.md §5.3, §9.8). It never reaches
                # the label either -- only `auto` does. The note comes from
                # the pipeline.
                return Acted()
            # Nothing to push, or a withholding finding (DESIGN.md §9.8). A
            # blessed feedstock whose recipe already matches is the one of
            # those swage still acts on.
            acted = _label(github, pull) if decision.labels else Acted()
            if not plan.unchanged:
                # A finding withholding a change swage has in hand: not a
                # reading to record, because the recipe and the release
                # disagree and saying so is the pushed comment's job. What
                # the recipe says about extras is true either way.
                return _noticed(github, pull, acted, plan)
            # After the label, not before: a label that did not land changes
            # which closing sentence is true.
            acted = _say(
                github,
                pull,
                acted,
                no_change_comment(
                    release,
                    declared_in,
                    acted.outcome or decision.outcome,
                    config,
                    plan.findings,
                ),
            )
            return _noticed(github, pull, acted, plan)

        try:
            pushed = git.push(
                pull, planned_commits(config, plan, migration, inspection)
            )
        except ForgeError as exc:
            # Nothing landed, so nothing is degraded; a `reason` and a note
            # rather than a `stopped`, because a plan exists.
            return Acted(
                outcome="failed", reason="the push failed", notes=(failure_reason(exc),)
            )

        # A migration is never automerged (v1 §7), so it takes the comment path.
        acted = _arm(
            github,
            pull,
            decision,
            plan,
            config,
            release,
            pushed.sha,
            migration,
            switched=inspection.to if inspection.text is not None else "",
        )
        return _noticed(github, pull, acted, plan)

    return write


def planned_commits(
    config: FeedstockConfig,
    plan: Plan,
    migration: Migration | None,
    inspection: Inspection,
) -> list[Commit]:
    """What a push puts on the branch, in order: the conversion, the
    dependency edit, and the switch to `hint`, each a commit of its
    own so each can be read and reverted alone (v1 §7.1; DESIGN.md §9.8).
    `apply` commits the same list to a checkout (§12.1).
    """
    release = release_of(plan)
    commits = []
    if migration is not None:
        commits.append(
            Commit(
                conversion_message(
                    migration.forge_config_added,
                    migration.reported_concerns,
                    migration.review.damage,
                    condition_rows(migration.review.conditions),
                    migration.renames,
                ),
                {
                    RECIPE_V0: None,
                    RECIPE_V1: migration.recipe_text,
                    CONDA_FORGE_YML: migration.forge_config_text,
                },
                migration.renames,
            )
        )
    if migration is not None or not plan.unchanged:
        source = upstream_location(plan.recipe, config)
        correction = plan.correction
        moved = correction.moved if correction is not None else ()
        replaced = (
            [edit.summary for edit in correction.replaced]
            if correction is not None
            else []
        )
        floors = [plan.floor_change] if plan.floor_change is not None else []
        floor = " ".join(change.committed for change in (*floors, *plan.raised_skips))
        commits.append(
            Commit(
                commit_message(release, source, moved, floor, replaced),
                {RECIPE_V1: plan.rendered},
            )
        )
    if inspection.text is not None:
        commits.append(
            Commit(
                switch_message(inspection.was, inspection.to),
                {CONDA_FORGE_YML: inspection.text},
            )
        )
    return commits


def _noticed(github: GitHub, pull: BotPullRequest, acted: Acted, plan: Plan) -> Acted:
    """Leave the constraints comment where the recipe has such an entry.

    Last, after whatever this run itself had to say, and posted once like
    any other comment: it is the same sentence every run until somebody
    changes the recipe (DESIGN.md §9.7).
    """
    if not plan.extra_constraints:
        return acted
    return _say(github, pull, acted, constraints_comment(plan.extra_constraints))


def _say(github: GitHub, pull: BotPullRequest, acted: Acted, body: str) -> Acted:
    """Leave ``body`` on ``pull`` unless it already carries it word for word.

    A pull request swage reads twice is one it would otherwise comment on
    twice, and the second comment says nothing the first did not. Comparing
    bodies rather than looking for swage's trailer keeps a pull request whose
    situation has moved -- a finding since answered, a commit since pushed --
    getting the comment that now applies.
    """
    try:
        if body in github.comments(pull.repo, pull.number):
            return acted
        github.comment(pull.repo, pull.number, body)
    except ForgeError:
        return replace(acted, notes=(*acted.notes, NO_RECORD))
    return acted


def _label(github: GitHub, pull: BotPullRequest) -> Acted:
    """Label a pull request that needs no change while its CI is still running
    (DESIGN.md §9.8).

    A failure falls back to the bucket whose line already asks the reader for
    the label, while the window it names is still open; the comment that
    follows says the same thing.
    """
    try:
        arm_automerge(github, pull)
    except ForgeError as exc:
        return Acted(
            outcome="awaiting-ci",
            notes=(f"labeling failed: {failure_reason(exc)}",),
        )
    return Acted()


def _arm(
    github: GitHub,
    pull: BotPullRequest,
    decision: Decision,
    plan: Plan,
    config: FeedstockConfig,
    release: str,
    sha: str,
    migration: Migration | None = None,
    switched: str = "",
) -> Acted:
    """Label or explain, as the very next call after the push (v1 §5.5).
    ``migration`` is the conversion just pushed, which gets a comment of its
    own, and ``switched`` what a push carrying the switch set
    `bot.inspection` to.
    """
    findings = plan.findings
    declared_in = plan.upstream.declared_in
    # Where the recipe already matched, the switch is the whole of the push.
    changed = migration is not None or not plan.unchanged
    edits = edits_of(plan)
    if decision.labels:
        try:
            arm_automerge(github, pull)
        except ForgeError as exc:
            # The hazard v1 §5.5 is named for: swage's commit has broken
            # conda-forge's own path for this pull request.
            return Acted(
                outcome="needs-review",
                reason=(
                    f"pushed {sha[:7]}, but the label did not land -- merge it yourself"
                ),
                notes=(f"labeling failed: {failure_reason(exc)}",),
                pushed=sha,
            )
        return _say(
            github,
            pull,
            Acted(pushed=sha),
            automerge_comment(release, declared_in, switched, changed, edits),
        )

    notes: tuple[str, ...] = ()
    if migration is not None:
        # The conversion asks for a rerender of its own.
        comment = migration_comment(
            release, findings, migration.forge_config_added, switched
        )
    elif decision.outcome == "rerendering":
        comment = rerender_comment(release, declared_in, switched, edits)
    else:
        comment = refusal_comment(
            release,
            findings,
            config,
            switched,
            declared_in,
            changed,
            rerender=bool(plan.raised_skips),
            edits=edits,
        )
    try:
        github.comment(pull.repo, pull.number, comment)
    except ForgeError:
        notes = (NO_COMMENT,)
    # No outcome: the decision's stands, and it stands for a dry run too.
    return Acted(notes=notes, pushed=sha)


def release_of(plan: Plan) -> str:
    """`name version` of the release planned against, or just the name where
    the version could not be read.
    """
    upstream = plan.upstream.primary
    return f"{upstream.name} {upstream.version}" if upstream.version else upstream.name
