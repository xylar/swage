"""Order a requirements section, leaving the recipe's lines where they are
(DESIGN.md §9.6).

A line the recipe has keeps its place. A new upstream line goes after its
nearest upstream predecessor, and a new conda-forge-only one goes last. Only
the lines under a header or between markers swage writes are gathered.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from .attribute import KEPT_UNEXPLAINED
from .model import PlannedConditional, PlannedEntry

__all__ = ["EMBEDDED", "Place", "embedded_key", "order_requirements"]

#: Where the recipe states a line: which entry of the section, and which line
#: inside it, for an entry stating several under one condition.
Place = tuple[int, int]

#: How an `embedded_extras` expansion's provenance is labeled, which is what
#: finds its lines again once the section is ordered.
EMBEDDED = "embedded_extras:"


@dataclass(frozen=True)
class _Item:
    """What is placed as one: a line, an expansion, or an extra's block."""

    entries: tuple[PlannedEntry, ...]
    #: None where the recipe has none of it.
    place: Place | None
    #: Upstream's position for it, an expansion just after its parent. None
    #: where upstream declares none of it.
    rank: tuple[int, int] | None
    #: The extra whose header it belongs under, where the section has headers.
    extra: str | None = None
    #: Recipe-owned structure: `python`, `pip`, the pins.
    structure: bool = False


def order_requirements(
    planned: Mapping[str, PlannedEntry],
    places: Mapping[str, Place],
    upstream_order: Mapping[str, int],
    *,
    headed: bool = False,
) -> tuple[PlannedEntry, ...]:
    """One section's requirements in the order swage writes them.

    ``places`` says where the recipe has each key of ``planned``, and lacks
    the ones it does not have. ``upstream_order`` maps a conda name to its
    position in upstream's declaration order (`AttributionIndex.order`).
    ``headed`` is whether each extra's lines are written under a header, which
    describes every line below it.
    """
    ranks = {key: _rank(entry, upstream_order) for key, entry in planned.items()}
    extras = {
        rank[0]: entry.provenance.detail
        for entry, rank in zip(planned.values(), ranks.values(), strict=True)
        if rank is not None and entry.provenance.origin == "upstream-extra"
    }
    items = []
    for key, entry in planned.items():
        rank = ranks[key]
        extra = None
        if headed:
            if entry.provenance.origin == "upstream-extra":
                extra = entry.provenance.detail
            elif entry.provenance.origin == "config-add" and rank is not None:
                # An expansion sits under its parent's header.
                extra = extras.get(rank[0])
        items.append(
            _Item((entry,), places.get(key), rank, extra, _is_structure(entry))
        )
    items = _gathered(items, lambda item: embedded_key(item.entries[0]))
    items = _gathered(items, lambda item: item.extra)
    return tuple(
        entry for item in _headers_last(_arranged(items)) for entry in item.entries
    )


def embedded_key(entry: PlannedEntry) -> str | None:
    """The `name[extra]` an expansion line stands in for, or None."""
    provenance = entry.provenance
    if provenance.origin != "config-add" or not provenance.detail.startswith(EMBEDDED):
        return None
    return provenance.detail[len(EMBEDDED) :].partition(" (")[0]


def _rank(
    entry: PlannedEntry, upstream_order: Mapping[str, int]
) -> tuple[int, int] | None:
    provenance = entry.provenance
    if isinstance(entry, PlannedConditional) and entry.preserved:
        # A conditional swage can explain ranks as the dependency it states:
        # its condition is a blessed build variant (v1 §3.3.4).
        mapping = provenance.mapping
        position = None if mapping is None else upstream_order.get(mapping.conda_name)
        return None if position is None else (position, 0)
    if provenance.origin == "recipe-kept":
        return None
    position = upstream_order.get(entry.name)
    if provenance.origin == "config-add":
        return None if position is None else (position, 1)
    return (len(upstream_order) if position is None else position, 0)


def _is_structure(entry: PlannedEntry) -> bool:
    return (
        entry.provenance.origin == "recipe-kept"
        and entry.provenance.detail != KEPT_UNEXPLAINED
    )


def _gathered(items: list[_Item], label: Callable[[_Item], str | None]) -> list[_Item]:
    """``items`` with those sharing a label made one, at its first line."""
    groups: dict[str, list[_Item]] = {}
    for item in items:
        key = label(item)
        if key is not None:
            groups.setdefault(key, []).append(item)
    gathered: list[_Item] = []
    for item in items:
        key = label(item)
        if key is None:
            gathered.append(item)
        elif key in groups:
            members = _arranged(groups.pop(key))
            gathered.append(
                _Item(
                    tuple(entry for member in members for entry in member.entries),
                    min((m.place for m in members if m.place), default=None),
                    min((m.rank for m in members if m.rank), default=None),
                    item.extra,
                )
            )
    return gathered


def _arranged(items: Iterable[_Item]) -> list[_Item]:
    """The recipe's items in the recipe's order, with the new ones added."""
    arranged: list[_Item] = []
    declared: list[tuple[tuple[int, int], _Item]] = []
    leading: list[_Item] = []
    trailing: list[_Item] = []
    had: list[tuple[Place, _Item]] = []
    for item in items:
        if item.place is not None:
            had.append((item.place, item))
        elif item.rank is not None:
            declared.append((item.rank, item))
        else:
            (leading if item.structure else trailing).append(item)
    arranged = leading + [item for _, item in sorted(had, key=lambda pair: pair[0])]
    for rank, item in sorted(declared, key=lambda pair: pair[0]):
        arranged.insert(_slot(rank, arranged), item)
    # No upstream order to inherit, so alphabetical.
    return arranged + sorted(trailing, key=lambda item: item.entries[0].name)


def _slot(rank: tuple[int, int], arranged: list[_Item]) -> int:
    """Where a new upstream line goes: after its nearest predecessor, else
    before its nearest successor, else after the structure. Never between two
    lines the recipe states in one entry.
    """
    ranked = [
        (item.rank, number)
        for number, item in enumerate(arranged)
        if item.rank is not None
    ]
    before = [pair for pair in ranked if pair[0] <= rank]
    if before:
        slot = max(before)[1] + 1
        while slot < len(arranged) and _one_entry(arranged[slot - 1], arranged[slot]):
            slot += 1
        return slot
    if ranked:
        slot = min(ranked)[1]
        while slot > 0 and _one_entry(arranged[slot - 1], arranged[slot]):
            slot -= 1
        return slot
    return max(
        (number + 1 for number, item in enumerate(arranged) if item.structure),
        default=0,
    )


def _one_entry(first: _Item, second: _Item) -> bool:
    return (
        first.place is not None
        and second.place is not None
        and first.place[0] == second.place[0]
    )


def _headers_last(arranged: list[_Item]) -> list[_Item]:
    """Extras' blocks moved below the last line that is not an extra's, which
    would otherwise read as belonging to the header above it. A
    conda-forge-only line may follow one.
    """
    last = max(
        (
            number
            for number, item in enumerate(arranged)
            if item.extra is None and (item.structure or item.rank is not None)
        ),
        default=-1,
    )
    above = arranged[: last + 1]
    return [
        *(item for item in above if item.extra is None),
        *(item for item in above if item.extra is not None),
        *arranged[last + 1 :],
    ]
