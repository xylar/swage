"""Ordering tests (DESIGN.md §9.6).

A line the recipe has keeps its place; only a new one is placed, and only the
lines under a comment swage writes are gathered.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence

from swage.plan import PlannedRequirement, Provenance, order_requirements
from swage.plan.attribute import KEPT_UNEXPLAINED
from swage.plan.order import Place

UPSTREAM_ORDER = {"apache-airflow": 0, "requests": 1, "databricks": 2, "pandas": 3}

PYTHON = "python >=${{ python_min }}"
PIN = "${{ pin_subpackage(name, exact=True) }}"


def _upstream(text: str) -> PlannedRequirement:
    return PlannedRequirement(text, Provenance("upstream-core", "upstream"))


def _extra(text: str, extra: str) -> PlannedRequirement:
    return PlannedRequirement(text, Provenance("upstream-extra", f"extra:{extra}"))


def _kept(text: str) -> PlannedRequirement:
    return PlannedRequirement(text, Provenance("recipe-kept", "recipe_owned"))


def _unexplained(text: str) -> PlannedRequirement:
    """A line swage kept without being able to explain it (design-v1.md 3.3.6)."""
    return PlannedRequirement(text, Provenance("recipe-kept", KEPT_UNEXPLAINED))


def _added(text: str) -> PlannedRequirement:
    return PlannedRequirement(text, Provenance("config-add", "config/f.yaml"))


def _expansion(text: str, key: str) -> PlannedRequirement:
    return PlannedRequirement(
        text, Provenance("config-add", f"embedded_extras:{key} (config/f.yaml)")
    )


def _ordered(
    recipe: Sequence[PlannedRequirement],
    new: Sequence[PlannedRequirement] = (),
    order: Mapping[str, int] = UPSTREAM_ORDER,
    *,
    headed: bool = False,
    places: Mapping[str, Place] | None = None,
) -> list[str]:
    """The lines as swage writes them, given what the recipe has, in its
    order, and what it does not.
    """
    if places is None:
        places = {entry.text: (number, 0) for number, entry in enumerate(recipe)}
    entries = order_requirements(
        # New lines first, since the plan computes upstream's before it reads
        # the recipe: the result must not depend on it.
        {entry.text: entry for entry in (*new, *recipe)},
        places,
        order,
        headed=headed,
    )
    return [entry.text for entry in entries if isinstance(entry, PlannedRequirement)]


def test_the_recipes_lines_stay_where_they_are() -> None:
    """Neither `python` first nor upstream's order is a reason to move one."""
    recipe = [
        _upstream("pandas >=2.3.3"),
        _kept("pip"),
        _added("zstandard >=0.20"),
        _kept(PIN),
        _unexplained("psycopg2-binary >=2.9.10"),
        _kept(PYTHON),
        _upstream("apache-airflow >=2.11.0"),
        _added("grpcio-gcp >=0.2.2"),
    ]
    assert _ordered(recipe) == [entry.text for entry in recipe]


def test_a_new_line_follows_its_nearest_upstream_predecessor() -> None:
    recipe = [
        _kept(PYTHON),
        _upstream("pandas"),
        _upstream("requests"),
        _upstream("apache-airflow"),
    ]
    assert _ordered(recipe, [_upstream("databricks")]) == [
        PYTHON,
        "pandas",
        "requests",
        "databricks",
        "apache-airflow",
    ]


def test_a_new_line_with_no_predecessor_goes_before_its_successor() -> None:
    recipe = [_kept(PYTHON), _upstream("pandas"), _upstream("requests")]
    assert _ordered(recipe, [_upstream("apache-airflow")]) == [
        PYTHON,
        "pandas",
        "apache-airflow",
        "requests",
    ]


def test_new_lines_follow_the_structure_where_nothing_else_is_upstreams() -> None:
    """In upstream's order, above the conda-forge-only lines."""
    recipe = [_kept(PYTHON), _kept("pip"), _unexplained("zlib")]
    new = [_upstream("pandas"), _upstream("requests")]
    assert _ordered(recipe, new) == [PYTHON, "pip", "requests", "pandas", "zlib"]


def test_new_conda_forge_only_lines_go_last_alphabetized() -> None:
    recipe = [_added("zlib"), _upstream("requests")]
    new = [_added("zstandard"), _added("grpcio-gcp")]
    assert _ordered(recipe, new) == ["zlib", "requests", "grpcio-gcp", "zstandard"]


def test_a_line_missing_from_the_index_goes_after_the_rest_of_upstreams() -> None:
    """Position 0 would be the default for a missing key and is badly wrong."""
    recipe = [_upstream("apache-airflow"), _upstream("pandas")]
    assert _ordered(recipe, [_upstream("mystery")]) == [
        "apache-airflow",
        "pandas",
        "mystery",
    ]


def test_a_new_line_does_not_split_an_entry_of_the_recipe() -> None:
    """`requests` and `pandas` are stated under one condition, and a line
    between them would leave the condition written twice.
    """
    recipe = [_upstream("requests"), _upstream("pandas"), _added("zlib")]
    places = {"requests": (0, 0), "pandas": (0, 1), "zlib": (1, 0)}
    assert _ordered(recipe, [_upstream("databricks")], places=places) == [
        "requests",
        "pandas",
        "databricks",
        "zlib",
    ]
    assert _ordered(
        [_upstream("pandas"), _upstream("requests")],
        [_upstream("apache-airflow")],
        places={"pandas": (0, 0), "requests": (0, 1)},
    ) == ["apache-airflow", "pandas", "requests"]


PYHIVE = {"pyhive": 0, "pure-sasl": 0, "thrift": 0, "jmespath": 1}


def test_a_new_expansion_follows_its_parent_in_configs_order() -> None:
    """The `# start`/`# end` markers cover one run of lines (design-v1.md 6)."""
    expansion = [
        _expansion("thrift", "pyhive[sasl]"),
        _expansion("pure-sasl", "pyhive[sasl]"),
    ]
    assert _ordered(
        [_upstream("jmespath"), _upstream("pyhive")], expansion, PYHIVE
    ) == [
        "jmespath",
        "pyhive",
        "thrift",
        "pure-sasl",
    ]


def test_an_expansion_the_recipe_has_is_gathered_at_its_first_line() -> None:
    recipe = [
        _expansion("thrift", "pyhive[sasl]"),
        _upstream("jmespath"),
        _expansion("pure-sasl", "pyhive[sasl]"),
    ]
    assert _ordered(recipe, [_upstream("pyhive")], PYHIVE) == [
        "pyhive",
        "thrift",
        "pure-sasl",
        "jmespath",
    ]


EXTRAS = {"requests": 0, "click": 1, "pandas": 2, "pyarrow": 3, "redis": 4}


def test_an_extras_lines_are_gathered_below_what_is_not_an_extras() -> None:
    """The header describes every line under it, so `click` cannot follow one.

    Within a block, and from block to block, the recipe's order stands, and a
    conda-forge-only line may still follow one.
    """
    recipe = [
        _kept(PYTHON),
        _extra("redis", "redis"),
        _upstream("requests"),
        _extra("pyarrow", "pandas"),
        _upstream("click"),
        _added("zlib"),
    ]
    assert _ordered(recipe, [_extra("pandas", "pandas")], EXTRAS, headed=True) == [
        PYTHON,
        "requests",
        "click",
        "redis",
        "pandas",
        "pyarrow",
        "zlib",
    ]


def test_an_extras_lines_stay_put_where_no_header_is_written() -> None:
    """An output drawing one extra and no core has no header to explain."""
    recipe = [_extra("pyarrow", "pandas"), _kept(PYTHON), _extra("pandas", "pandas")]
    assert _ordered(recipe, (), EXTRAS) == ["pyarrow", PYTHON, "pandas"]


def test_an_expansion_goes_under_its_parents_header() -> None:
    order = {"requests": 0, "pandas": 1, "sqlalchemy": 1, "redis": 2}
    new = [_expansion("sqlalchemy", "pandas[sql]"), _extra("redis", "redis")]
    assert _ordered(
        [_upstream("requests"), _extra("pandas", "pandas")], new, order, headed=True
    ) == ["requests", "pandas", "sqlalchemy", "redis"]


def test_an_empty_section_orders_to_nothing() -> None:
    assert _ordered([]) == []


_NAMES = ("apache-airflow", "requests", "databricks", "pandas", "zlib", "alpha")


def test_ordering_moves_nothing_it_need_not_and_settles() -> None:
    """Ordering the result again changes nothing, whatever the section holds;
    and where no comment gathers lines, the recipe's keep their order.
    """
    make = (
        _upstream,
        _kept,
        _added,
        _unexplained,
        lambda text: _extra(text, "x"),
        lambda text: _expansion(text, "requests[y]"),
    )
    chance = random.Random(0)
    for _ in range(2000):
        names = chance.sample(_NAMES, len(_NAMES))
        known = chance.randint(0, len(names))
        headed = chance.random() < 0.5
        entries = {name: chance.choice(make)(name) for name in names}
        had, new = names[:known], names[known:]
        once = _ordered(
            [entries[name] for name in had],
            [entries[name] for name in new],
            headed=headed,
        )
        assert sorted(once) == sorted(names)
        assert _ordered([entries[name] for name in once], headed=headed) == once
        expanded = any(
            entry.provenance.detail.startswith("embedded_extras:")
            for entry in entries.values()
        )
        if not headed and not expanded:
            assert [name for name in once if name in had] == had
