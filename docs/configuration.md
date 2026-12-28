# Quirks database

Everything swage knows about a particular feedstock lives in version-controlled
YAML under `config/`, so adjusting a quirk is a reviewable diff rather than a
code change.

```
config/
  defaults.yaml               # global policy
  name-map.yaml               # PyPI -> conda-forge, global
  families/<family>.yaml
  feedstocks/<feedstock>.yaml
```

Every file is validated against a schema with unknown keys forbidden, so a typo
is a startup error naming the file and line rather than a setting that silently
does nothing. `swage config` reads the whole tree and prints what it resolves
to; `swage config --feedstock <name>...` prints it for one or more feedstocks, which is the
cheapest way to check that an edit landed where you meant it to.

## Start from the message

swage names the key that answers each thing holding a feedstock, both in
`swage explain <feedstock>` and in the `FINDINGS.md` that
`swage draft <feedstock>` writes; the report's own line names the check and
what it found. If you arrived here holding one of those sentences, this is
where it goes:

| What swage said | Where the answer goes |
|---|---|
| `<line>` is in `<package>`'s `<section>` requirements and in no upstream version, or not in this upstream release | [`add_requirements`](config/names.md#add_requirements) to keep the line, [`retire`](config/names.md#retire) to delete it — or [`name_map`](config/names.md#name_map), where the diff shows swage adding the same package under another name |
| `<line>` in `<package>`'s `<section>` requirements is upstream's name for what conda-forge publishes as `<other>` | [`name_map`](config/names.md#name_map) |
| `<req>` resolved to `<name>`, dropping extra `<extra>` | [`name_map`](config/names.md#name_map) or [`embedded_extras`](config/extras.md#embedded_extras) |
| `<name>` was matched by guesswork rather than by a lookup | [`name_map`](config/names.md#name_map) |
| `<line>` in `<package>`'s `<section>` requirements comes from upstream extra `<extra>`, which this output does not list | [`outputs`](config/extras.md#outputs) |
| upstream extra `<extra>` is neither carried by an output nor declined | [`extras_as_outputs`](config/extras.md#extras_as_outputs) or [`outputs`](config/extras.md#outputs) |
| an output is built from upstream extra `<extra>`, which no longer declares | [`extras_as_outputs`](config/extras.md#extras_as_outputs) |
| `<line>` in `<package>`'s `<section>` requirements is a template swage does not recognize | [`recipe_owned`](config/names.md#recipe_owned) |
| cannot plan `<section>`: it states `<name>` conditionally and upstream does not | [`variant_conditions`](config/names.md#variant_conditions), where the condition selects a build variant |
| `<name> <bound>` is a temporary constraint — re-check whether it is still needed | [`temporary_constraints`](config/names.md#temporary_constraints) to keep waiting, [`constraints`](config/names.md#constraints) if it is meant to hold |
| requires `<package> <version>`, and this recipe builds `<other>` | [`source_versions`](config/trust.md#source_versions) where swage should keep the second source's version in step; otherwise edit `context` by hand |
| `<line>` is a temporary requirement — re-check whether it is still needed | [`temporary_requirements`](config/names.md#temporary_requirements) to keep waiting, [`add_requirements`](config/names.md#add_requirements) if the recipe is meant to keep it |
| `<line>` was a temporary bound in `<package>`'s `<section>` requirements and is no longer there | delete its [`temporary_requirements`](config/names.md#temporary_requirements) or [`temporary_constraints`](config/names.md#temporary_constraints) entry, or put the bound back in the recipe |
| platform-conditional constraint for `<name>` | [`built_everywhere`](config/names.md#built_everywhere), where conda-forge builds `<name>` for every target this package is built for |
| build-conditional constraint for `<name>` | [`built_everywhere`](config/names.md#built_everywhere), same question |
| `run_constrained` bounds `<name>`, which upstream declares only under its `<extra>` extra | [`run_constraints`](config/names.md#run_constraints) |
| would remove `<req>` (gone in `<version>`) | [`removals`](config/trust.md#removals) |
| upstream computed `requires-dist` at build time | [`dynamic_dependencies`](config/trust.md#dynamic_dependencies) |
| the python test ran only on the minimum Python | [`test_matrix`](config/trust.md#test_matrix) |
| entry point `<line>` is dropped, because upstream no longer declares a script by that name | [`entry_points`](config/trust.md#entry_points), if the recipe's list is meant to stay |
| swage does not write to this feedstock at all | [`trust`](config/trust.md#trust) |
| `trust` is `propose` for this feedstock | [`trust`](config/trust.md#trust) |
| `<output>` is built from which of these sources? | [`outputs[].upstream`](config/upstream.md#outputsupstream) |

Three things swage says have no key, and no config file will make them go away:

- **this output also builds for a platform other than the one it is built on** —
  whether a cross-compilation block should repeat a `host` change is a
  judgment about that recipe, and there is nowhere to record it. Mirror the
  change by hand, or leave it. What *is* recorded is the other half:
  [`pure_python_build_tools`](config/upstream.md#pure_python_build_tools) names
  the build requirements a cross build takes from the host prefix, and a change
  confined to those is not reported at all.
- **this recipe builds `<name> <version>`**, and one of its own outputs asks for
  a different one. Fix the version the recipe's source is pinned at — usually a
  `context` variable the version bump missed. swage writes nothing outside a
  requirements block, so it can report this and not act on it.
- **the recipe declares no source**, and the other refusals swage reports before
  it plans anything. Those are recipe shapes swage will not touch.

## The keys, by subject

- **[Trust and policy](config/trust.md)** — `trust`, `removals`,
  `dynamic_dependencies`, `test_matrix`, `entry_points`, `grayskull`. How much
  may merge with nobody looking.
- **[Where metadata comes from](config/upstream.md)** — `upstream`,
  `outputs[].upstream`, `default_build_requires`, `pure_python_build_tools`.
  Which release swage reconciles against, and where that release's declaration
  lives.
- **[Extras](config/extras.md)** — `extras_as_outputs`, `outputs`,
  `outputs[].run.exclude`, `embedded_extras`. What becomes of an upstream extra,
  and of a dependency a package ships without.
- **[Names and requirement lines](config/names.md)** — `name_map`,
  `add_requirements`, `temporary_requirements`, `retire`, `constraints`,
  `temporary_constraints`,
  `run_constraints`, `built_everywhere`, `recipe_owned`. Individual lines swage cannot account for
  on its own.

## Layering

Three layers merge, defaults → family → feedstock, with the more specific layer
winning. What "winning" means differs by key, and the difference is deliberate:

| Key | Across layers |
|---|---|
| `trust` | `config/trust.yaml` or the feedstock's own file, most specific first; never a family |
| `grayskull` | `config/grayskull.yaml` or the feedstock's own file, not both; never a family |
| `trust`, `upstream`, `removals`, `dynamic_dependencies`, `test_matrix`, `entry_points`, `source_versions` | the most specific value that is set, whole |
| `extras_as_outputs` | the most specific entry, **whole** — a feedstock restating it replaces the family's, `suffix` included |
| `outputs` | merged per output name |
| `constraints`, `temporary_constraints`, `run_constraints`, `built_everywhere` | merged per package name, most specific wins |
| `name_map`, `embedded_extras` | an ordered stack, most specific first — never flattened, so a lookup can report *which file* answered |
| `add_requirements`, `retire`, `recipe_owned` | the union of every layer |

The unions are the ones worth understanding. A family retires a name for every
feedstock in it, and a feedstock naming something of its own must not cancel
that; `recipe_owned` behaves the same way, because a feedstock blessing one
local template expression would otherwise un-bless `python`, `pip` and
`pin_subpackage` and stop every line it has.

That `name_map` and `embedded_extras` stay a stack is what lets swage say where
a requirement came from, and where a requirement came from is what it checks
before merging anything.

A feedstock with no file of its own is normal, and is what most of the fleet
looks like: it resolves to its family's settings, or to the defaults. A file
exists because swage needed teaching something about that feedstock, never
merely to say it is fine.

## Family membership

A family is a glob over feedstock names:

```yaml
family: google-cloud
match:
  feedstock: "google-cloud-*"
```

A feedstock may also name its family explicitly, which is how it joins a family
whose glob it does not match:

```yaml
feedstock: apache-airflow-providers-google
family: airflow-providers
```

If a feedstock names one family and a *different* family's glob also matches,
that is an error — families do not compose. So is a declared name that
disagrees with the file name, or a family that does not exist:

```
config/feedstocks/google-ads.yaml: feedstock is 'google-adds' but the file is
named google-ads.yaml
```

The part of a name the glob matched is that feedstock's **slug**, and family
templates are written against it: `apache-airflow-providers-apache-hive` under
`apache-airflow-providers-*` has the slug `apache-hive`, which is what
[`upstream.tag`](config/upstream.md#upstream) interpolates.

## Two rules worth stating twice

**`supported` and `skip` must be exhaustive**, on a feedstock that declares a
`skip` list at all. An upstream extra in neither list stops the feedstock. That
is the mechanism preventing a newly added upstream extra from silently
vanishing from a recipe, so it is deliberately an error and not a warning — and
declaring the list is what opts a feedstock into it.

**An empty list is not an absent key.** `"aiobotocore[boto3]": []` means
"declared, and it adds nothing" — a decision someone made. An absent key means
"unknown", which stops the feedstock.

## Writing a decision down

`swage draft <feedstock>` assembles a workbench under `~/.cache/swage/drafts/`
holding `FINDINGS.md`, both recipes, the diff, the upstream metadata swage
read, and a `config.yaml` drafted as far as it can be without deciding
anything. `--apply` copies that file into `config/feedstocks/`, beside an
existing one rather than over it. See [the walkthrough](walkthrough.md) for the
loop it belongs to.

Comments in `config/` are read by whoever reviews the fleet. Keep them about
the feedstock — what was decided and what it rests on — rather than about
swage's own history.
