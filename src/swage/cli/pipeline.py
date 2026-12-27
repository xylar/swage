"""One pipeline for `scan`, `update`, `status` and `audit` (DESIGN.md §12.2).

``` select -> which feedstocks locate -> the pull request to act on, or the
default branch read -> recipe, .ci_support, config, previous version declare ->
the release, current and previous plan -> Plan decide -> Decision act -> push,
label, comment record -> Record ```

Two switches: whether to write, which is ``act``, and whether the subject is a
pull request or a feedstock, which is the `Subject`. One feedstock's failure is
that feedstock's failure, a `failed` record; only something wrong with the run
itself stops the command.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Protocol

from packaging.version import InvalidVersion, Version

from swage.config import (
    ConfigError,
    ConfigTree,
    FeedstockConfig,
    ManualUpstream,
    MappingLayer,
    NoUpstream,
)
from swage.forge import (
    HINT,
    RECIPE_V1,
    BotPullRequest,
    CiStatus,
    CiSupport,
    Fetcher,
    ForgeError,
    GitHub,
    Inspection,
    NotFound,
    build_resolver,
    correct_source_versions,
    discover_feedstocks,
    download,
    fetch_upstream,
    open_bot_pull_requests,
    others_comments,
    plan_inspection,
    previous_version,
    read_ci_support,
    read_feedstock,
    repository,
    upstream_location,
    v0_versions,
    verify_ci,
)
from swage.forge.feedstock import RECIPE_V0
from swage.mapping import PackageIndex
from swage.migrate import (
    Migration,
    MigrationError,
    convert_recipe,
    plan_migration,
)
from swage.plan import (
    Correction,
    Decision,
    Finding,
    Plan,
    PlanError,
    builds_per_python,
    check_preconditions,
    conda_forge_python_min,
    decide,
    needs_python_min,
    plan_recipe,
    replace_packages,
    resolve_python_min,
    withheld,
)
from swage.recipe import Recipe, RecipeError, read_recipe
from swage.run import Outcome, Record, record
from swage.upstream import NothingToReconcile, RecipeUpstream, UpstreamError

from .complete import FEEDSTOCKS, remember
from .unread import declaration_record

__all__ = [
    "DAMAGED_CONVERSION",
    "HELD_BACK",
    "NOT_PUSHED",
    "NO_DISTRIBUTION",
    "NO_SUCH_FEEDSTOCK",
    "PLANNED_AGAINST_CONVERSION",
    "UNMAINTAINED",
    "Act",
    "Acted",
    "NameSources",
    "Subject",
    "config_layers",
    "consider",
    "consider_feedstock",
    "do_nothing",
    "failure_reason",
    "missing",
    "plan_at",
    "plan_pull",
    "pushed_note",
    "select_feedstocks",
    "switch_note",
    "switch_only",
]

#: Said of a pull request swage has a change ready for and will not push,
#: because of the rung: a fact about the config, not the run.
NOT_PUSHED = "trust: never -- swage never pushes to this feedstock"

#: Said of a pull request swage has a change for and will not offer, because a
#: finding withholds it (DESIGN.md §9.7). The same in a dry run and a run that
#: wrote. `held_back` completes it with the finding, which the headline beside
#: it need not name: that is the first finding in the table's order.
HELD_BACK = "swage pushes nothing while a check says the change itself may be wrong"


def held_back(findings: Sequence[Finding]) -> str:
    """`HELD_BACK`, naming what withholds the push."""
    more = f" (+{len(findings) - 1} more)" if len(findings) > 1 else ""
    return f"{HELD_BACK}: {findings[0].said}{more}"


#: The line beside a feedstock whose config says it packages no python
#: distribution, or that nobody maintains it. The config's own paragraph is the
#: stop.
NO_DISTRIBUTION = "packages no python distribution"
UNMAINTAINED = "config says nobody maintains this feedstock"

#: The stop for a feedstock named on the command line that GitHub has never
#: heard of.
NO_SUCH_FEEDSTOCK = (
    "no such feedstock\n"
    "  conda-forge/{feedstock}-feedstock does not exist -- check the name"
)

#: Said of a v0 feedstock audited on its default branch, whose recipe swage read
#: by converting one.
PLANNED_AGAINST_CONVERSION = (
    "this feedstock is still on the old recipe format, so everything below is "
    "about the recipe `swage update --migrate` would convert it into"
)

#: Said beside it where the conversion is one swage read back and found wrong,
#: so the plan's findings are not mistaken for a sound recipe's.
DAMAGED_CONVERSION = (
    "the conversion everything below is about is one swage found wrong: "
    "`swage migrate {feedstock}` says where, and it has to be fixed by hand "
    "before any of it can be written"
)


def switch_note(was: str, to: str = HINT) -> str:
    """Said of a pull request whose push sets `bot.inspection` to `hint`
    (DESIGN.md §5.3), in a dry run and a run that wrote alike.
    """
    return f"conda-forge.yml: bot.inspection {was} -> {to}, in a commit of its own"


def switch_only(to: str = HINT) -> str:
    """The line beside a pull request whose recipe already matches and whose
    push is the switch alone.
    """
    return f"recipe already matches; conda-forge.yml's bot.inspection goes to {to}"


def pushed_note(sha: str) -> str:
    """Said of a pull request swage has just written to; the mirror of
    `NOT_PUSHED`.
    """
    return f"pushed {sha[:7]} to the pull request"


@dataclass(frozen=True)
class NameSources:
    """The two name-resolution layers nobody writes by hand (v1 §3.2), loaded
    once per run.
    """

    index: PackageIndex
    grayskull: MappingLayer[str]


@dataclass(frozen=True)
class Subject:
    """What one pass of the pipeline is about (DESIGN.md §12.2): a bot pull
    request's head, a feedstock's default branch, or a local checkout.
    """

    ref: str
    pull: BotPullRequest | None = None
    #: How many open bot pull requests the feedstock had where swage looked, and
    #: 0 where it did not.
    open_pulls: int = 0
    #: Whether a v0 recipe is converted and planned against rather than
    #: reported as needing migration: `update --migrate`, and every audit.
    convert: bool = False
    #: What was noticed about the feedstock before anything was planned, said
    #: on every record about it (audit's hygiene).
    notes: tuple[str, ...] = ()
    #: Where a checkout `swage apply` commits to reads the feedstock as
    #: conda-forge has it, and None for anything else. A checkout is acted on
    #: like a pull request, with no pull request (DESIGN.md §12.1).
    published: GitHub | None = None

    @property
    def local(self) -> bool:
        return self.published is not None

    @classmethod
    def pull_request(
        cls, pull: BotPullRequest, open_pulls: int = 0, convert: bool = False
    ) -> Subject:
        return cls(pull.head_sha, pull, open_pulls, convert)

    @classmethod
    def default_branch(cls, ref: str, notes: tuple[str, ...] = ()) -> Subject:
        return cls(ref, convert=True, notes=notes)

    @classmethod
    def checkout(cls, ref: str, published: GitHub) -> Subject:
        return cls(ref, convert=True, published=published)


@dataclass(frozen=True)
class Acted:
    """What a command did about one pull request, where it did anything. Empty
    from `scan`.
    """

    #: Replaces the decision's outcome where what happened differs from what
    #: was decided: a push that failed, or a label that did not land.
    outcome: Outcome | None = None
    reason: str = ""
    notes: tuple[str, ...] = ()
    stopped: str = ""
    #: The commit swage pushed, where it pushed one.
    pushed: str = ""


class Act(Protocol):
    """What a command does about a pull request it has read, planned and
    decided about: the write switch of DESIGN.md §12.2. ``pull`` is None for
    a checkout (§12.1). ``migration`` is the conversion to push underneath
    the dependency edit, and ``inspection`` the `conda-forge.yml` to push
    above it (§5.3).
    """

    def __call__(
        self,
        config: FeedstockConfig,
        pull: BotPullRequest | None,
        plan: Plan,
        decision: Decision,
        migration: Migration | None,
        inspection: Inspection,
    ) -> Acted: ...


def do_nothing(
    config: FeedstockConfig,
    pull: BotPullRequest | None,
    plan: Plan,
    decision: Decision,
    migration: Migration | None,
    inspection: Inspection,
) -> Acted:
    """Record what would happen: every command but `update` (design-v1.md 8)."""
    return Acted()


# --- select --------------------------------------------------------------------


def select_feedstocks(
    github: GitHub,
    tree: ConfigTree,
    family: str | None = None,
    # The concrete containers rather than `Sequence[str]`, which a bare `str`
    # satisfies one character at a time.
    feedstock: list[str] | tuple[str, ...] | None = None,
    everything: bool = False,
) -> tuple[str, ...]:
    """Which feedstocks this run covers (v1 §8).

    Named feedstocks skip discovery and are not checked against it. Order is
    the order given, duplicates dropped. A family is named exactly, because
    scanning nothing looks like a clean run.
    """
    if feedstock:
        return tuple(dict.fromkeys(feedstock))
    if not everything and family not in tree.families:
        known = ", ".join(sorted(tree.families)) or "none"
        raise ConfigError(tree.root, f"no such family '{family}'; known: {known}")
    found = discover_feedstocks(github)
    # Everything discovered, because completion needs every feedstock that
    # exists (v1 §8.3).
    remember(FEEDSTOCKS, found)
    if everything:
        return found
    return tuple(name for name in found if _family_of(tree, name) == family)


def _family_of(tree: ConfigTree, feedstock: str) -> str | None:
    """The family owning ``feedstock``, or None where that is ambiguous, which
    is reported per feedstock when it is scanned.
    """
    try:
        family = tree.family_for(feedstock)
    except ConfigError:
        return None
    return family.family if family is not None else None


def missing(
    feedstock: str,
    layers: tuple[str, ...],
    discovered: bool,
) -> Record:
    """A feedstock with no repository behind it.

    Discovered, it is a team that is not a feedstock (v1 §3.4), which is what
    `all-members` is: nothing to act on, so no reason. Named, it is a typo,
    and reporting it as nothing to do says the feedstock was read and is fine.
    """
    if discovered:
        return record(feedstock, "unchanged", config_layers=layers)
    return record(
        feedstock,
        "failed",
        stopped=NO_SUCH_FEEDSTOCK.format(feedstock=feedstock),
        config_layers=layers,
    )


def config_layers(
    tree: ConfigTree, feedstock: str, config: FeedstockConfig
) -> tuple[str, ...]:
    """The files that decided this feedstock's quirks, most specific first."""
    layers = []
    if feedstock in tree.feedstocks:
        layers.append(f"config/feedstocks/{feedstock}.yaml")
    # Only where it decided something.
    if feedstock in tree.listed_rungs:
        layers.append("config/trust.yaml")
    if config.hint_grayskull == "config/grayskull.yaml":
        layers.append("config/grayskull.yaml")
    if config.family is not None:
        layers.append(f"config/families/{config.family}.yaml")
    layers.append("config/defaults.yaml")
    return tuple(layers)


# --- locate: the pull request --------------------------------------------------


def consider_feedstock(
    github: GitHub,
    tree: ConfigTree,
    feedstock: str,
    names: NameSources,
    fetch: Fetcher = download,
    act: Act = do_nothing,
    migrate: bool = False,
    skip: Callable[[BotPullRequest], str | None] | None = None,
    discovered: bool = False,
) -> Record:
    """Locate one feedstock's bot pull request and run the pipeline on it: the
    newest open one that bumps a version (v1 §8).

    ``skip`` says why a pull request is not read at all, or None where it is;
    `update --all` passes one (DESIGN.md §12.1). ``discovered`` says the name
    came from the team listing rather than the command line, which decides
    what a missing repository means (`missing`).
    """
    try:
        config = tree.for_feedstock(feedstock)
    except ConfigError as exc:
        # A feedstock with no file of its own can still match two family globs,
        # which load-time validation cannot see (v1 §4).
        return record(feedstock, "failed", stopped=str(exc))
    layers = config_layers(tree, feedstock, config)

    if config.unmaintained:
        # Before the pull request listing, because this is the path that writes;
        # the listing drops an archived feedstock and nothing carries this one.
        return record(
            feedstock,
            "skipped",
            reason=UNMAINTAINED,
            stopped=config.unmaintained,
            config_layers=layers,
        )

    try:
        pulls = open_bot_pull_requests(github, feedstock)
    except NotFound:
        return missing(feedstock, layers, discovered)
    except ForgeError as exc:
        return record(feedstock, "failed", stopped=str(exc), config_layers=layers)

    if not pulls:
        return record(feedstock, "unchanged", config_layers=layers)

    # Newest first: superseded bumps pile up, and only the newest describes a
    # release anyone wants (design-v1.md 3.4.1).
    for pull in reversed(pulls):
        why = skip(pull) if skip is not None else None
        if why is not None:
            # No `head`: this is not a reading of the pull request, and the
            # next run looks for the one that was.
            return record(
                feedstock,
                "unchanged",
                reason=why,
                config_layers=layers,
                pull_request=pull.number,
                pull_requests=len(pulls),
            )
        subject = Subject.pull_request(pull, len(pulls), convert=migrate)
        considered = consider(github, config, subject, names, layers, fetch, act)
        if considered is not None:
            return considered

    # Every one of them was a migration, which changes no version (v1 §3.4.1),
    # and no number of them stops the bot filing version bumps: nothing to act
    # on (DESIGN.md §16). `pull_requests` keeps the count.
    return record(
        feedstock, "unchanged", config_layers=layers, pull_requests=len(pulls)
    )


# --- read, declare, plan, decide, act, record ----------------------------------


def consider(
    github: GitHub,
    config: FeedstockConfig,
    subject: Subject,
    names: NameSources,
    layers: tuple[str, ...],
    fetch: Fetcher = download,
    act: Act = do_nothing,
) -> Record | None:
    """The pipeline from `read` on, for one subject.

    None where the subject is a pull request that is not a version update
    (v1 §3.4.1); the caller decides what that means.
    """
    feedstock = config.feedstock
    pull = subject.pull
    about = _recorder(feedstock, subject, layers)

    # --- read
    try:
        files = read_feedstock(github, feedstock, subject.ref)
    except ForgeError as exc:
        return about("failed", stopped=failure_reason(exc))

    recipe_text = files.recipe
    conversion: Migration | None = None
    # Said on every record about a plan against a conversion, and empty on
    # every other path, so what follows carries it unconditionally.
    converted_notes: tuple[str, ...] = ()
    previous: str | None = None
    if recipe_text is None:
        head_version: str | None = None
        if pull is not None:
            # A migration is left alone here too: a conversion rides along
            # with a version update and nothing else (v1 §7). Where either
            # version cannot be read, the pull request is still reported.
            try:
                base_version, head_version = v0_versions(github, pull)
            except ForgeError as exc:
                return about("failed", stopped=str(exc))
            if base_version is not None and base_version == head_version:
                return None
        if not subject.convert:
            # v0 is routed, not parsed (v1 §3.1). Named on a pull request,
            # which is a version update waiting on the conversion.
            return about(
                "needs-migration",
                reason=_awaiting_conversion(head_version) if pull is not None else "",
                notes=(NOT_PUSHED,) if config.trust == "never" else (),
            )
        # Converted first, then planned against (v1 §7). No `previous_version`:
        # a conversion is worth pushing whether or not the version moved.
        try:
            conversion = plan_migration(github, feedstock, subject.ref)
        except MigrationError as exc:
            return about("needs-migration", stopped=str(exc))
        except ForgeError as exc:
            # A read the conversion's render needed, not the conversion.
            return about("failed", stopped=str(exc))
        recipe_text = conversion.recipe_text
        # A checkout's conversion is committed, and its commit message says
        # what these would.
        if pull is None and not subject.local:
            converted_notes = (PLANNED_AGAINST_CONVERSION,)
            if conversion.review.damage:
                converted_notes = (
                    *converted_notes,
                    DAMAGED_CONVERSION.format(feedstock=feedstock),
                )
    elif pull is not None:
        # A migration -- a rebuild for a new Python -- changes no version, so
        # there is nothing to reconcile the recipe does not already have.
        try:
            previous = previous_version(github, pull, recipe_text)
        except ForgeError as exc:
            return about("failed", stopped=str(exc))
        if previous is None:
            return None

    # Who wrote the recipe's comments, which swage keeps where another
    # maintainer did (DESIGN.md §16). Not of a conversion: the converted
    # recipe is always reviewed, and has no history of its own to read.
    others: Mapping[str, tuple[str, ...]] = {}
    if conversion is None:
        try:
            others = others_comments(github, feedstock, subject.ref, recipe_text)
        except ForgeError as exc:
            return about("failed", stopped=failure_reason(exc))

    # --- declare and plan
    try:
        plan = (
            plan_pull(github, config, pull, recipe_text, names, fetch, others)
            if pull is not None
            else plan_at(
                github,
                config,
                subject.ref,
                recipe_text,
                names,
                fetch,
                previous=(
                    _published_upstream(subject.published, config, recipe_text, fetch)
                    if subject.published is not None
                    else None
                ),
                others=others,
            )
        )
    except NothingToReconcile:
        declaration = config.upstream
        if isinstance(declaration, ManualUpstream):
            return declaration_record(
                about,
                github,
                config,
                declaration,
                pull,
                recipe_text,
                fetch,
                notes=converted_notes,
            )
        assert isinstance(declaration, NoUpstream)
        return about(
            "not-read",
            reason=NO_DISTRIBUTION,
            stopped=declaration.reason,
            notes=converted_notes,
        )
    except (ForgeError, PlanError, RecipeError, UpstreamError) as exc:
        return about("failed", stopped=str(exc), notes=converted_notes)

    # --- decide
    converted = conversion is not None
    # What a command acts on: a pull request or a checkout, and not a default
    # branch.
    acting = pull is not None or subject.local
    inspection = (
        _inspection(github, config, subject.ref, conversion) if acting else Inspection()
    )
    # The switch is a change like any other, and one alone is worth pushing
    # (DESIGN.md §9.8).
    unchanged = plan.unchanged and inspection.text is None
    ci = (
        _merge_check(github, pull, plan, unchanged)
        if pull is not None and not converted
        else None
    )
    # A converted recipe gets human eyes whatever the findings say (v1 §7); they
    # are still reported.
    decision = decide(
        plan.findings,
        unchanged,
        config,
        ci,
        converted=converted,
        pull_request=pull is not None,
        rerenders=bool(plan.raised_skips),
    )
    if decision.outcome == "needs-migration":
        # The bucket's own heading already says v0; the note earns its place
        # only under another verdict.
        converted_notes = ()

    # --- act
    # Last, and only once the decision is made. Nothing above this line writes.
    acted = (
        act(config, pull, plan, decision, conversion, inspection) if acting else Acted()
    )
    # Said of a push; a checkout's act lists what it committed itself.
    switching = pull is not None and inspection.text is not None and decision.pushes
    # Where the switch is the whole change it is the sentence beside the
    # name; beside a recipe change, or under a finding, it is a note.
    alone = switching and plan.unchanged and not plan.findings

    notes = (*converted_notes, *acted.notes)
    if switching and not alone:
        notes = (switch_note(inspection.was, inspection.to), *notes)
    if inspection.note:
        notes = (*notes, inspection.note)
    if pull is not None:
        # Facts about what this run did with the pull request, and about the
        # change it has in hand; an audit has neither.
        if config.trust == "never" and (converted or not plan.unchanged):
            notes = (NOT_PUSHED, *notes)
        elif acted.pushed:
            notes = (pushed_note(acted.pushed), *notes)
        elif not unchanged and not converted and (held := withheld(plan.findings)):
            notes = (held_back(held), *notes)

    # --- record
    return about(
        acted.outcome or decision.outcome,
        ci=ci,
        plan=plan,
        decision=decision,
        previous=previous,
        upstream_source=upstream_location(plan.recipe, config),
        reason=acted.reason or (switch_only(inspection.to) if alone else ""),
        notes=notes,
        stopped=acted.stopped,
        pushed=acted.pushed,
        inspection=inspection.to if switching else "",
        inspection_was=inspection.was if switching else "",
    )


def _inspection(
    github: GitHub,
    config: FeedstockConfig,
    ref: str,
    conversion: Migration | None,
) -> Inspection:
    """What becomes of `conda-forge.yml` at ``ref`` (DESIGN.md §5.3): a
    retired spelling of `hint` is switched to `hint` wherever swage writes,
    and `update` where config says so. A conversion is already rewriting the
    file, so the switch is made to what it wrote.

    A read that fails leaves the file alone and says so; the recipe is
    still worth its own push.
    """
    if config.trust == "never":
        return Inspection()
    text = conversion.forge_config_text if conversion is not None else None
    try:
        repo = f"conda-forge/{config.feedstock}-feedstock"
        update = config.hint_grayskull is not None
        return plan_inspection(github, repo, ref, text, update=update)
    except ForgeError as exc:
        return Inspection(
            note=f"conda-forge.yml could not be read: {failure_reason(exc)}"
        )


def _awaiting_conversion(version: str | None) -> str:
    """The line beside a v0 feedstock whose bot pull request swage has not
    converted.
    """
    if version is None:
        return "a bot pull request whose version meta.yaml does not state plainly"
    return f"version update to {version}"


def _recorder(
    feedstock: str, subject: Subject, layers: tuple[str, ...]
) -> Callable[..., Record]:
    """Every record about this subject carries how it was reached."""

    def about(outcome: Outcome, notes: tuple[str, ...] = (), **rest: Any) -> Record:
        return record(
            feedstock,
            outcome,
            pull_request=subject.pull.number if subject.pull is not None else None,
            head=subject.ref,
            pull_requests=subject.open_pulls,
            config_layers=layers,
            notes=(*subject.notes, *notes),
            **rest,
        )

    return about


def _merge_check(
    github: GitHub, pull: BotPullRequest, plan: Plan, unchanged: bool
) -> CiStatus | None:
    """Whether CI clears this pull request for the merge only a person can make.

    Asked only where the answer would change something: a change to push is
    conda-forge's to merge (v1 §5.1), and a held one is nobody's. Merging a
    no-change pull request is a person's job on every rung (v1 §5.2.2). A
    read that fails comes back unverified, carrying the reason.
    """
    if not unchanged or plan.findings:
        return None
    try:
        return verify_ci(github, pull)
    except ForgeError as exc:
        return CiStatus(reason=f"CI could not be checked: {failure_reason(exc)}")


def failure_reason(exc: ForgeError) -> str:
    """The half of a command failure worth putting on a report line: the
    program's stderr, carried on the error rather than parsed out of the
    message.
    """
    return " ".join(exc.said.split()) or str(exc).partition("\n")[0]


# --- declare and plan, for one ref ---------------------------------------------


def plan_pull(
    github: GitHub,
    config: FeedstockConfig,
    pull: BotPullRequest,
    recipe_text: str,
    names: NameSources,
    fetch: Fetcher = download,
    others: Mapping[str, tuple[str, ...]] = MappingProxyType({}),
) -> Plan:
    """Read one bot pull request's recipe and compute what swage would write.

    The pull request contributes the ref `.ci_support` is read from and the
    previous version's metadata (v1 §3.3.7).
    """
    return plan_at(
        github,
        config,
        pull.head_sha,
        recipe_text,
        names,
        fetch,
        previous=_previous_upstream(github, config, pull, fetch),
        others=others,
    )


def plan_at(
    github: GitHub,
    config: FeedstockConfig,
    ref: str,
    recipe_text: str,
    names: NameSources,
    fetch: Fetcher = download,
    previous: RecipeUpstream | None = None,
    others: Mapping[str, tuple[str, ...]] = MappingProxyType({}),
) -> Plan:
    """Read a recipe at any ref and compute what swage would write for it.

    ``previous`` is optional: without it every removal is unclassified and
    kept (v1 §3.3.7). ``others`` is the comments another maintainer wrote
    (DESIGN.md §16). Callers handle `ForgeError`, `PlanError`,
    `RecipeError` and `UpstreamError`, each a fact about one feedstock.
    """
    # Checked before anything is parsed (v1 §3.3.5).
    check_preconditions(recipe_text)
    recipe = read_recipe(recipe_text)
    # A package conda-forge has replaced, renamed before planning because the
    # planner writes `host` whole and the line can be there (DESIGN.md §9.6).
    replaced_text, replacements = replace_packages(recipe)
    if replacements:
        recipe = read_recipe(replaced_text)
    # Only the recipe can say whether `.ci_support` has to be fetched: a noarch
    # output needs the floor and the platform axis, an arch output its pythons
    # (DESIGN.md §9.1).
    ci_support = (
        read_ci_support(github, config.feedstock, ref)
        if needs_python_min(recipe) or builds_per_python(recipe)
        else CiSupport()
    )
    python_min = resolve_python_min(recipe, ci_support.files)
    upstream = fetch_upstream(recipe, config, github, fetch, ref)

    # A second source's version, corrected before planning because it changes
    # which release an output is reconciled against (v1 §3.6.5). The plan
    # keeps the recipe as read: the correction is part of the change.
    moved: tuple[str, ...] = ()
    if config.source_versions == "auto":
        corrected, source_edits = correct_source_versions(
            recipe, upstream, config, fetch
        )
        if source_edits:
            moved = tuple(edit.summary for edit in source_edits)
            recipe = read_recipe(corrected)
            upstream = fetch_upstream(recipe, config, github, fetch, ref)
    correction = (
        Correction(recipe_text, moved, replacements) if moved or replacements else None
    )

    plan = plan_recipe(
        recipe,
        upstream,
        config,
        build_resolver(config, names.index, names.grayskull),
        python_min,
        previous=previous,
        pythons=ci_support.pythons,
        platforms=ci_support.platforms,
        pinned=ci_support.pinned,
        conda_forge_floor=conda_forge_python_min(ci_support.files),
        others=others,
        python_mins=ci_support.python_mins,
    )
    return plan if correction is None else replace(plan, correction=correction)


def _previous_upstream(
    github: GitHub,
    config: FeedstockConfig,
    pull: BotPullRequest,
    fetch: Fetcher,
) -> RecipeUpstream | None:
    """The metadata for the version the recipe reflected before this bump, read
        from the recipe on the branch the pull request targets (v1 §3.3.7).

    That branch still has `meta.yaml` where a conversion rides along on the
    pull request, so it is converted to be read, and written nowhere.

    Failure is an answer: the removal is unclassified and kept.
    """
    try:
        base = read_recipe(_base_recipe(github, config.feedstock, pull.base_ref))
        return fetch_upstream(base, config, github, fetch, pull.base_ref)
    except (ForgeError, MigrationError, RecipeError, UpstreamError):
        return None


def _published_upstream(
    published: GitHub,
    config: FeedstockConfig,
    recipe_text: str,
    fetch: Fetcher,
) -> RecipeUpstream | None:
    """The metadata for the version a checkout bumps from, read from the
    recipe on the feedstock's default branch (DESIGN.md §6.4).

    None where that branch is not at an earlier version: the checkout bumps
    nothing, or it is a maintenance branch, and what a later release declares
    says nothing about what this one dropped. Failure is an answer here too.
    """
    try:
        ref = repository(published, config.feedstock).default_branch
        base = read_recipe(_base_recipe(published, config.feedstock, ref))
        if not _earlier(base, read_recipe(recipe_text)):
            return None
        return fetch_upstream(base, config, published, fetch, ref)
    except (ForgeError, MigrationError, RecipeError, UpstreamError):
        return None


def _earlier(base: Recipe, head: Recipe) -> bool:
    """Whether ``base`` is at an earlier version, and False where either
    version is missing or cannot be ordered."""
    try:
        return Version(base.context["version"]) < Version(head.context["version"])
    except (KeyError, InvalidVersion):
        return False


def _base_recipe(github: GitHub, feedstock: str, ref: str) -> str:
    repo = f"conda-forge/{feedstock}-feedstock"
    try:
        return github.file(repo, RECIPE_V1, ref)
    except NotFound:
        return convert_recipe(github.file(repo, RECIPE_V0, ref), feedstock).text
