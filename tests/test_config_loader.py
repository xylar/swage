"""Tests for the quirks database loader (design-v1.md 4).

The loader's job is to merge three layers without losing track of which layer
said what, and to fail legibly when a file is wrong. Both halves are tested
here against trees built on the fly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from swage.config import ConfigError, NoUpstream, find_config_root, load_config

from .conftest import WriteTree

DEFAULTS = "trust: never\nrecipe_owned:\n  names: [python, pip]\n"


def test_feedstock_without_a_file_inherits_its_family(write_tree: WriteTree) -> None:
    """Most of the ~490 feedstocks will never have a file of their own."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "upstream:\n"
                "  source: archive\n"
            ),
        }
    )
    resolved = load_config(root).for_feedstock("demo-widget")
    assert resolved.family == "demo"
    assert resolved.upstream is not None


def test_unmatched_feedstock_falls_back_to_defaults(write_tree: WriteTree) -> None:
    root = write_tree({"defaults.yaml": DEFAULTS})
    resolved = load_config(root).for_feedstock("something-else")
    assert resolved.family is None
    assert resolved.trust == "never"
    assert resolved.upstream is None


def test_feedstock_overrides_family(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                'family: demo\nmatch:\n  feedstock: "demo-*"\n'
                "dynamic_dependencies: review\n"
            ),
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\nfamily: demo\ndynamic_dependencies: auto\n"
            ),
        }
    )
    resolved = load_config(root).for_feedstock("demo-widget")
    assert resolved.dynamic_dependencies == "auto"


@pytest.mark.parametrize(
    ("key", "old"), [("dynamic_dependencies", "trust"), ("source_versions", "never")]
)
def test_v1_policy_spellings_are_refused(
    write_tree: WriteTree, key: str, old: str
) -> None:
    """DESIGN.md §5.3: v1's spellings were read through 2.0 and no longer are."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": f"feedstock: demo\n{key}: {old}\n",
        }
    )
    with pytest.raises(ConfigError, match=key) as excinfo:
        load_config(root)
    assert excinfo.value.line == 2


def test_a_policy_value_outside_the_vocabulary_is_refused(
    write_tree: WriteTree,
) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": "feedstock: demo\nremovals: trust\n",
        }
    )
    with pytest.raises(ConfigError, match="removals") as excinfo:
        load_config(root)
    assert excinfo.value.line == 2


def test_name_map_layers_are_ordered_and_carry_provenance(
    write_tree: WriteTree,
) -> None:
    """Resolution is first-match-wins across layers, and says which won."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "name-map.yaml": "docker: docker-py\nshared: from-global\n",
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "name_map:\n"
                "  shared: from-family\n"
                "  kubernetes: python-kubernetes\n"
            ),
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\n"
                "family: demo\n"
                "name_map:\n"
                "  shared: from-feedstock\n"
            ),
        }
    )
    name_map = load_config(root).for_feedstock("demo-widget").name_map
    assert [layer.source for layer in name_map.layers] == [
        "config/feedstocks/demo-widget.yaml",
        "config/families/demo.yaml",
        "config/name-map.yaml",
    ]
    assert name_map.lookup("shared") == (
        "from-feedstock",
        "config/feedstocks/demo-widget.yaml",
    )
    assert name_map.lookup("kubernetes") == (
        "python-kubernetes",
        "config/families/demo.yaml",
    )
    assert name_map.lookup("docker") == ("docker-py", "config/name-map.yaml")
    assert name_map.lookup("never-heard-of-it") is None


def test_embedded_extras_empty_list_is_not_absent(write_tree: WriteTree) -> None:
    """Declared-but-empty has to survive the merge as its own answer."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "embedded_extras:\n"
                '  "aiobotocore[boto3]": []\n'
            ),
        }
    )
    extras = load_config(root).for_feedstock("demo-widget").embedded_extras
    assert "aiobotocore[boto3]" in extras
    assert extras.lookup("aiobotocore[boto3]") == ((), "config/families/demo.yaml")
    assert extras.lookup("pandas[sql-other]") is None


def test_embedded_extras_in_the_defaults_are_the_last_layer(
    write_tree: WriteTree,
) -> None:
    """An extra meaning the same everywhere is written once, and a family or
    feedstock entry for the same key still wins.
    """
    root = write_tree(
        {
            "defaults.yaml": (
                DEFAULTS + "embedded_extras:\n"
                '  "psycopg[binary]": []\n'
                '  "httpx[http2]": [h2]\n'
            ),
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "embedded_extras:\n"
                '  "httpx[http2]": [h2 >=3]\n'
            ),
        }
    )
    extras = load_config(root).for_feedstock("demo-widget").embedded_extras
    assert [layer.source for layer in extras.layers] == [
        "config/families/demo.yaml",
        "config/defaults.yaml",
    ]
    assert extras.lookup("psycopg[binary]") == ((), "config/defaults.yaml")
    assert extras.lookup("httpx[http2]") == (("h2 >=3",), "config/families/demo.yaml")


def test_unknown_key_is_an_error_with_a_line_number(write_tree: WriteTree) -> None:
    """A typo is a startup error with a line number, not a silent no-op."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            # `trust` misspelled on line 4.
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "trsut: propose\n"
                "upstream:\n"
                "  source: archive\n"
            ),
        }
    )
    with pytest.raises(ConfigError) as excinfo:
        load_config(root)
    assert excinfo.value.line == 4
    assert "trsut" in str(excinfo.value)


def test_nested_error_points_at_the_nested_line(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "upstream:\n"
                "  source: github\n"
                "  repo: apache/airflow\n"
                '  tag: "providers-{slug}/{version}"\n'
            ),
        }
    )
    with pytest.raises(ConfigError) as excinfo:
        load_config(root)
    # `metadata` is missing from the github upstream block, which starts at 4.
    assert excinfo.value.line == 4
    assert "metadata" in str(excinfo.value)


def test_schema_errors_name_the_file_they_came_from(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\n"
                "extras_as_outputs:\n"
                '  suffix: "{name}-with-{extra}"\n'
                "  supported: [pandas]\n"
                "  skip: [pandas]\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="both 'supported' and 'skip'") as excinfo:
        load_config(root)
    assert excinfo.value.path.name == "demo-widget.yaml"


def test_invalid_yaml_reports_its_line(write_tree: WriteTree) -> None:
    root = write_tree({"defaults.yaml": "trust: never\n  bad: indent\n"})
    with pytest.raises(ConfigError) as excinfo:
        load_config(root)
    assert excinfo.value.line is not None
    assert "invalid YAML" in str(excinfo.value)


def test_missing_defaults_is_an_error(write_tree: WriteTree) -> None:
    root = write_tree({"name-map.yaml": "docker: docker-py\n"})
    with pytest.raises(ConfigError, match="required config file is missing"):
        load_config(root)


def test_filename_must_match_the_declared_name(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": 'family: nope\nmatch:\n  feedstock: "demo-*"\n',
        }
    )
    with pytest.raises(ConfigError, match="family is 'nope'"):
        load_config(root)


def test_unknown_family_reference_is_an_error(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo-widget.yaml": "feedstock: demo-widget\nfamily: ghost\n",
        }
    )
    with pytest.raises(ConfigError, match="unknown family 'ghost'"):
        load_config(root)


def test_two_matching_families_is_an_error(write_tree: WriteTree) -> None:
    """Families do not compose, so an ambiguous match must not pick one."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": 'family: demo\nmatch:\n  feedstock: "demo-*"\n',
            "families/widgets.yaml": (
                'family: widgets\nmatch:\n  feedstock: "*-widget"\n'
            ),
        }
    )
    tree = load_config(root)
    with pytest.raises(ConfigError, match="matches several families"):
        tree.for_feedstock("demo-widget")


def test_declared_family_conflicting_with_a_glob_is_an_error(
    write_tree: WriteTree,
) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": 'family: demo\nmatch:\n  feedstock: "demo-*"\n',
            "families/widgets.yaml": (
                'family: widgets\nmatch:\n  feedstock: "*-widget"\n'
            ),
            "feedstocks/demo-widget.yaml": "feedstock: demo-widget\nfamily: demo\n",
        }
    )
    with pytest.raises(ConfigError, match="belongs to one family"):
        load_config(root)


def test_declared_family_need_not_match_the_glob(write_tree: WriteTree) -> None:
    """An explicit `family:` is how a feedstock joins a family it doesn't match."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": 'family: demo\nmatch:\n  feedstock: "demo-*"\n',
            "feedstocks/oddball.yaml": "feedstock: oddball\nfamily: demo\n",
        }
    )
    assert load_config(root).for_feedstock("oddball").family == "demo"


def test_outputs_merge_per_output_name(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\n"
                "match:\n"
                '  feedstock: "demo-*"\n'
                "outputs:\n"
                "  shared:\n"
                "    run:\n"
                "      core: true\n"
            ),
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\n"
                "family: demo\n"
                "outputs:\n"
                "  own:\n"
                "    run:\n"
                "      core: false\n"
                "      extras: [pandas]\n"
            ),
        }
    )
    outputs = load_config(root).for_feedstock("demo-widget").outputs
    assert set(outputs) == {"shared", "own"}
    assert outputs["shared"].run.core is True
    assert outputs["own"].run.extras == ("pandas",)


def test_find_config_root_walks_up(write_tree: WriteTree) -> None:
    root = write_tree({"defaults.yaml": DEFAULTS})
    nested = root.parent / "a" / "b"
    nested.mkdir(parents=True)
    assert find_config_root(nested) == root.resolve()


def test_find_config_root_without_a_database(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"no config/defaults\.yaml"):
        find_config_root(tmp_path)


def test_missing_config_root_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="config root does not exist"):
        load_config(tmp_path / "nope")


def test_recipe_owned_is_required_of_the_defaults(write_tree: WriteTree) -> None:
    """Without `python` and `pip` blessed, G1 blocks every feedstock there is.

    Load-bearing enough that it is stated in the file rather than defaulted in
    code, where a config commit could not reach it (design-v1.md 3.3.6).
    """
    with pytest.raises(ConfigError, match="recipe_owned"):
        load_config(write_tree({"defaults.yaml": "trust: never\n"}))


def test_a_feedstock_extends_the_recipe_owned_allowlist(write_tree: WriteTree) -> None:
    """Extending, not replacing -- overriding would un-bless the global set."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nrecipe_owned:\n  functions: [cdt]\n"
            ),
        }
    )
    owned = load_config(root).for_feedstock("demo").recipe_owned
    assert owned.functions == ("cdt",)
    assert owned.names == ("python", "pip")


def test_a_family_and_a_feedstock_both_extend_it(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/fam.yaml": (
                "family: fam\nmatch:\n  feedstock: 'demo*'\n"
                "recipe_owned:\n  functions: [pin_subpackage]\n"
            ),
            "feedstocks/demo.yaml": (
                "feedstock: demo\nfamily: fam\nrecipe_owned:\n  functions: [cdt]\n"
            ),
        }
    )
    owned = load_config(root).for_feedstock("demo").recipe_owned
    assert set(owned.functions) == {"cdt", "pin_subpackage"}
    assert owned.names == ("python", "pip")


def test_a_feedstock_with_no_recipe_owned_gets_the_defaults(
    write_tree: WriteTree,
) -> None:
    root = write_tree(
        {"defaults.yaml": DEFAULTS, "feedstocks/demo.yaml": "feedstock: demo\n"}
    )
    assert load_config(root).for_feedstock("demo").recipe_owned.names == (
        "python",
        "pip",
    )


def test_add_requirements_carries_the_file_that_asked_for_it(
    write_tree: WriteTree,
) -> None:
    """Provenance needs the file, not just the line (design-v1.md 3.3).

    A `config-add` line is only explained if swage can say which config entry
    explains it, so the source travels with the text.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nadd_requirements:\n  run:\n"
                "    - line: grpcio-gcp >=0.2.2\n"
                "      reason: conda-forge splits the grpc extra differently\n"
            ),
        }
    )
    added = load_config(root).for_feedstock("demo").add_requirements
    assert [(a.text, a.source) for a in added.get("run")] == [
        ("grpcio-gcp >=0.2.2", "config/feedstocks/demo.yaml")
    ]
    assert added.get("host") == ()


def test_an_added_requirement_is_permanent_unless_it_says_otherwise(
    write_tree: WriteTree,
) -> None:
    """The flag that keeps a workaround from becoming policy (design-v1.md 3.3.14).

    Defaulting the other way would be the wrong risk: an entry somebody meant
    as permanent and left unflagged is reported once too often, while a
    workaround that silently became permanent is the failure the whole shape
    exists to prevent.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nadd_requirements:\n  run:\n"
                "    - line: grpcio-gcp >=0.2.2\n"
                "      reason: conda-forge splits the grpc extra differently\n"
                "temporary_requirements:\n  run:\n"
                "    - line: snowflake-connector-python !=4.4.0\n"
                "      reason: 4.4.0 on conda-forge is broken\n"
            ),
        }
    )
    added = load_config(root).for_feedstock("demo").add_requirements
    assert [(a.text, a.temporary) for a in added.get("run")] == [
        ("grpcio-gcp >=0.2.2", False),
        ("snowflake-connector-python !=4.4.0", True),
    ]


def test_a_temporary_requirement_still_needs_a_reason(write_tree: WriteTree) -> None:
    """It is the only thing the next reader has to decide whether to retire it."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\ntemporary_requirements:\n  run:\n"
                "    - line: snowflake-connector-python !=4.4.0\n"
                "      reason: TODO\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="needs a reason"):
        load_config(root)


def test_saying_there_is_nothing_to_read_needs_a_reason(write_tree: WriteTree) -> None:
    """The entry stops swage planning a feedstock, so it says what it packages.

    Reviewed as a description of the fleet, `source: none` on its own is
    indistinguishable from a feedstock nobody got round to configuring
    properly. The sentence is the difference.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nupstream:\n  source: none\n  reason: TODO\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="what this feedstock packages"):
        load_config(root)


def test_nothing_to_read_is_recorded_with_what_the_feedstock_builds(
    write_tree: WriteTree,
) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nupstream:\n  source: none\n"
                "  reason: a Fortran library, whose bindings are their own feedstock\n"
            ),
        }
    )

    upstream = load_config(root).for_feedstock("demo").upstream

    assert isinstance(upstream, NoUpstream)
    assert upstream.reason.startswith("a Fortran library")


def test_a_family_and_a_feedstock_both_add_requirements(write_tree: WriteTree) -> None:
    """Each may have its own reason; the specific one does not cancel the other."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/fam.yaml": (
                "family: fam\nmatch:\n  feedstock: 'demo*'\n"
                "add_requirements:\n  host:\n"
                "    - line: setuptools\n      reason: the family builds with it\n"
            ),
            "feedstocks/demo.yaml": (
                "feedstock: demo\nfamily: fam\n"
                "add_requirements:\n  host:\n"
                "    - line: wheel\n      reason: this recipe builds a wheel by hand\n"
                "  run:\n    - line: six\n      reason: conda-forge needs it here\n"
            ),
        }
    )
    added = load_config(root).for_feedstock("demo").add_requirements
    assert {a.text for a in added.get("host")} == {"setuptools", "wheel"}
    assert [a.text for a in added.get("run")] == ["six"]


def test_an_added_requirement_without_a_reason_is_refused(
    write_tree: WriteTree,
) -> None:
    """design-v1.md 4: the schema refuses what a draft ships with.

    A tool that emits skeletons makes the typing free and leaves the thinking
    exactly as expensive, so an entry with nothing in the `reason` field is the
    predictable result and the one thing the schema can catch.
    """
    for reason in ("", "   ", "TODO", "todo"):
        root = write_tree(
            {
                "defaults.yaml": DEFAULTS,
                "feedstocks/demo.yaml": (
                    "feedstock: demo\nadd_requirements:\n  run:\n"
                    f"    - line: freetds\n      reason: {reason!r}\n"
                ),
            }
        )
        with pytest.raises(ConfigError) as raised:
            load_config(root)
        assert "reason" in str(raised.value)
        assert "freetds" in str(raised.value)


def test_an_entry_naming_an_output_reaches_only_that_output(
    write_tree: WriteTree,
) -> None:
    """A line that belongs to one package must not land on the others.

    `gdal` builds 21 outputs over 48 native libraries; a section-wide entry is
    the only form there was, and it would have put every library in every
    output (design-v1.md 4).
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\n"
                "add_requirements:\n"
                "  run:\n"
                "    - line: everywhere\n      reason: every output needs it\n"
                "  outputs:\n"
                "    demo-with-extras:\n"
                "      run:\n"
                "        - line: here-only\n"
                "          reason: only the bundle needs it\n"
            ),
        }
    )
    added = load_config(root).for_feedstock("demo").add_requirements

    assert [a.text for a in added.get("run")] == ["everywhere"]
    assert [a.text for a in added.get("run", "demo-with-extras")] == [
        "everywhere",
        "here-only",
    ]
    assert [a.text for a in added.get("run", "demo")] == ["everywhere"]
    assert added.get("host", "demo-with-extras") == ()


def test_an_extra_taken_whole_and_in_part_is_refused(write_tree: WriteTree) -> None:
    """The two say different things about one extra and nothing decides which.

    `extras` folds every dependency of it into this output; `from_extras`
    takes the named ones. An output claiming both has said the extra is and is
    not split, and swage would have to pick.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\noutputs:\n  demo-with-export:\n    run:\n"
                "      extras: [export]\n"
                "      from_extras:\n        export: [zarr]\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="from_extras"):
        load_config(root)


def test_taking_nothing_from_an_extra_is_refused(write_tree: WriteTree) -> None:
    """An empty list is not "none of it" -- leaving the extra out says that."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\noutputs:\n  demo-with-export:\n    run:\n"
                "      from_extras:\n        export: []\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="takes nothing from"):
        load_config(root)


def test_a_constraint_without_a_reason_is_refused(write_tree: WriteTree) -> None:
    """A bound kept against upstream is as much a decision as a line kept.

    The argument that made `reason` required on `add_requirements` applies
    unchanged: an entry that silences a check and explains nothing is worse
    than the check.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                'feedstock: demo\nconstraints:\n  numpy:\n    bound: "<3"\n'
                "    reason: TODO\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="reason"):
        load_config(root)


def test_a_bound_is_permanent_or_temporary_never_both(write_tree: WriteTree) -> None:
    """The two make opposite claims about the same name."""
    entry = '    bound: "<3"\n    reason: numpy 3 is untested here\n'
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                f"feedstock: demo\nconstraints:\n  numpy:\n{entry}"
                f"temporary_constraints:\n  numpy:\n{entry}"
            ),
        }
    )
    with pytest.raises(ConfigError, match="both 'constraints' and"):
        load_config(root)


def test_a_bound_is_never_two_of_the_three_kinds(write_tree: WriteTree) -> None:
    """`overruled_constraints` is a third claim, not a flag on the other two.

    It replaces upstream's bounds where they intersect to nothing, so it does
    not even combine with a key that narrows them.
    """
    entry = '    bound: ">=0.5.35"\n    reason: upstream caps it for its own tests\n'
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                f"feedstock: demo\ntemporary_constraints:\n  google-apitools:\n{entry}"
                f"overruled_constraints:\n  google-apitools:\n{entry}"
            ),
        }
    )
    with pytest.raises(ConfigError, match="'temporary_constraints' and"):
        load_config(root)


def test_overruled_constraints_merge_per_package_name(write_tree: WriteTree) -> None:
    """Most-specific-wins, like the two keys it sits beside."""
    entry = '    bound: ">=0.5.35"\n    reason: {why}\n'
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\nmatch:\n  feedstock: 'demo-*'\n"
                "overruled_constraints:\n  google-apitools:\n"
                + entry.format(why="the family's reason")
            ),
            "feedstocks/demo-one.yaml": (
                "feedstock: demo-one\nfamily: demo\n"
                "overruled_constraints:\n  google-apitools:\n"
                + entry.format(why="this feedstock's own reason")
            ),
        }
    )
    config = load_config(root).for_feedstock("demo-one")

    entries = config.overruled_constraints
    assert entries["google-apitools"].reason == "this feedstock's own reason"
    assert entries["google-apitools"].bound == ">=0.5.35"


def test_not_packaged_needs_a_reason(write_tree: WriteTree) -> None:
    """Shipping without a dependency is a decision, so it says what it weighed."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\nnot_packaged:\n  quickjs-ng:\n    reason: TODO\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="reason"):
        load_config(root)


def test_exclude_needs_a_reason(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo.yaml": (
                "feedstock: demo\noutputs:\n  demo:\n    run:\n"
                "      core: true\n      exclude:\n"
                "        build-helper:\n          reason: TODO\n"
            ),
        }
    )
    with pytest.raises(ConfigError, match="reason"):
        load_config(root)


def test_not_packaged_merges_per_package_name(write_tree: WriteTree) -> None:
    """Most-specific-wins: an entry is a statement about one dependency."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\nmatch:\n  feedstock: 'demo-*'\n"
                "not_packaged:\n  quickjs-ng:\n    reason: the family's reason\n"
            ),
            "feedstocks/demo-one.yaml": (
                "feedstock: demo-one\nfamily: demo\n"
                "not_packaged:\n  quickjs-ng:\n"
                "    reason: this feedstock's own reason\n"
            ),
        }
    )
    config = load_config(root).for_feedstock("demo-one")

    assert config.not_packaged["quickjs-ng"].reason == "this feedstock's own reason"


def test_built_everywhere_merges_per_package_name(write_tree: WriteTree) -> None:
    """A feedstock correcting its family's entry replaces it rather than adding.

    Each entry is a statement about one dependency, so the merge is the same
    one `constraints` and `run_constraints` use.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                "family: demo\nmatch:\n  feedstock: 'demo-*'\n"
                "built_everywhere:\n  greenlet:\n    reason: the family's reason\n"
                "  jpype1:\n    reason: conda-forge builds jpype1 everywhere\n"
            ),
            "feedstocks/demo-one.yaml": (
                "feedstock: demo-one\nfamily: demo\n"
                "built_everywhere:\n  greenlet:\n"
                "    reason: this feedstock's own reason\n"
            ),
        }
    )
    config = load_config(root).for_feedstock("demo-one")

    assert config.built_everywhere["greenlet"].reason == "this feedstock's own reason"
    assert "jpype1" in config.built_everywhere


def test_a_listed_feedstock_needs_no_file_of_its_own(write_tree: WriteTree) -> None:
    """The rung a whole batch was promoted on, for a feedstock with no quirks.

    This is what the list is for: ~350 of the fleet's feedstocks have nothing
    to teach swage, and a file whose entire content was a name and a rung
    recorded no decision anybody could check later (design-v1.md 5.4).
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "trust.yaml": (
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    resolved = load_config(root).for_feedstock("demo-widget")
    assert resolved.trust == "auto"
    assert resolved.trust_file == "config/trust.yaml"


def test_a_family_may_not_state_a_rung(write_tree: WriteTree) -> None:
    """A glob decides for feedstocks nobody has added yet.

    Which is the whole objection, and it holds for `never` as much as for
    `auto`: a family refusing every future member silences a feedstock nobody
    has looked at. The rung is stated by name, and `config/trust.yaml` makes
    that cost one line rather than one file (design-v1.md 5.4).
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": (
                'family: demo\nmatch:\n  feedstock: "demo-*"\ntrust: auto\n'
            ),
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "cannot set a trust rung" in str(caught.value)


def test_the_list_holds_a_family_member_back(write_tree: WriteTree) -> None:
    """Naming one member is how a family that behaves alike gains an exception."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "families/demo.yaml": 'family: demo\nmatch:\n  feedstock: "demo-*"\n',
            "trust.yaml": (
                "never:\n"
                "  - reason: more recipe than swage should be writing to.\n"
                "    feedstocks: [demo-widget]\n"
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-gadget]\n"
            ),
        }
    )
    tree = load_config(root)
    assert tree.for_feedstock("demo-widget").trust == "never"
    assert tree.for_feedstock("demo-gadget").trust == "auto"


def test_a_feedstock_file_without_a_rung_still_takes_the_listed_one(
    write_tree: WriteTree,
) -> None:
    """Having a file is not itself a statement about trust.

    A feedstock file exists where swage needed teaching, which is a different
    question from which rung the feedstock is on -- so a file that answers the
    first and is silent about the second leaves the list to answer it.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\nname_map:\n  Demo: demo\n"
            ),
            "trust.yaml": (
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    assert load_config(root).for_feedstock("demo-widget").trust == "auto"


def test_a_rung_stated_in_two_places_is_refused(write_tree: WriteTree) -> None:
    """The file would win, leaving the list asserting something untrue.

    Which is the failure the list has to be protected from: it is read as the
    set of feedstocks that may merge unattended, and an entry that decides
    nothing makes that reading wrong.
    """
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "feedstocks/demo-widget.yaml": "feedstock: demo-widget\ntrust: never\n",
            "trust.yaml": (
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "State the rung in one place" in str(caught.value)


def test_a_feedstock_listed_twice_is_refused(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "trust.yaml": (
                "auto:\n"
                "  - reason: audited with approval the only thing outstanding.\n"
                "    feedstocks: [demo-widget]\n"
                "never:\n"
                "  - reason: more recipe than swage should be writing to.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "demo-widget" in str(caught.value)


def test_a_batch_that_explains_nothing_is_refused(write_tree: WriteTree) -> None:
    """The list ends in unattended merges, so it owes the argument for each."""
    root = write_tree(
        {
            "defaults.yaml": DEFAULTS,
            "trust.yaml": "auto:\n  - reason: TODO\n    feedstocks: [demo-widget]\n",
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "earned this rung" in str(caught.value)


def test_where_a_rung_would_be_written_depends_on_what_exists(
    write_tree: WriteTree,
) -> None:
    """The remedy has to name a file somebody can go and edit.

    For most of the fleet that is the list, because the feedstock has no file
    and telling somebody to edit one is telling them to create it for the sake
    of one line.
    """
    root = write_tree(
        {
            "defaults.yaml": "trust: propose\nrecipe_owned:\n  names: [python]\n",
            "feedstocks/demo-widget.yaml": (
                "feedstock: demo-widget\nname_map:\n  Demo: demo\n"
            ),
        }
    )
    tree = load_config(root)
    assert tree.for_feedstock("demo-widget").trust_file == (
        "config/feedstocks/demo-widget.yaml"
    )
    assert tree.for_feedstock("demo-gadget").trust_file == "config/trust.yaml"


PROPOSE = "trust: propose\nrecipe_owned:\n  names: [python]\n"
HINTED = (
    "hint:\n"
    "  - reason: one maintainer, who merges only after swage has run.\n"
    "    feedstocks: [demo-widget]\n"
)


def test_a_listed_feedstock_is_switched_to_hint_grayskull(
    write_tree: WriteTree,
) -> None:
    """The switch is stated by name, in a batch with its reason, and a
    feedstock nobody named is left as it is (DESIGN.md §5.3).
    """
    root = write_tree({"defaults.yaml": PROPOSE, "grayskull.yaml": HINTED})
    tree = load_config(root)
    assert tree.for_feedstock("demo-widget").hint_grayskull == "config/grayskull.yaml"
    assert tree.for_feedstock("demo-gadget").hint_grayskull is None


def test_a_feedstock_file_can_state_the_switch(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": PROPOSE,
            "feedstocks/demo-widget.yaml": "feedstock: demo-widget\ngrayskull: hint\n",
        }
    )
    assert load_config(root).for_feedstock("demo-widget").hint_grayskull == (
        "config/feedstocks/demo-widget.yaml"
    )


def test_a_family_may_not_state_the_switch(write_tree: WriteTree) -> None:
    """A glob would decide for feedstocks nobody has looked at, as a rung would."""
    root = write_tree(
        {
            "defaults.yaml": PROPOSE,
            "families/demo.yaml": (
                'family: demo\nmatch:\n  feedstock: "demo-*"\ngrayskull: hint\n'
            ),
        }
    )
    with pytest.raises(ConfigError):
        load_config(root)


def test_a_switch_stated_in_two_places_is_refused(write_tree: WriteTree) -> None:
    root = write_tree(
        {
            "defaults.yaml": PROPOSE,
            "feedstocks/demo-widget.yaml": "feedstock: demo-widget\ngrayskull: hint\n",
            "grayskull.yaml": HINTED,
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "State it in one place" in str(caught.value)


def test_a_switch_swage_would_never_make_is_refused(write_tree: WriteTree) -> None:
    """`never` writes nothing, so a switch on it says something untrue."""
    root = write_tree(
        {
            "defaults.yaml": PROPOSE,
            "grayskull.yaml": HINTED,
            "trust.yaml": (
                "never:\n"
                "  - reason: more recipe than swage should be writing to.\n"
                "    feedstocks: [demo-widget]\n"
            ),
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "would never happen" in str(caught.value)


def test_a_switch_batch_that_explains_nothing_is_refused(
    write_tree: WriteTree,
) -> None:
    root = write_tree(
        {
            "defaults.yaml": PROPOSE,
            "grayskull.yaml": (
                "hint:\n  - reason: TODO\n    feedstocks: [demo-widget]\n"
            ),
        }
    )
    with pytest.raises(ConfigError) as caught:
        load_config(root)
    assert "earned the switch" in str(caught.value)
