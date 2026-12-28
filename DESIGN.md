# swage v2 — design

**Status:** draft, written against 1.0.0. Nothing here is built.

v2 is the same tool: the same scope, fleet, `config/`, commands, safety
rules and output. What changes is underneath. v1 grew one rule at a time out
of what the fleet taught it, and its internals record that history: three
implementations of one rule, a core function with seventeen parameters,
seventeen outcomes, fourteen gates of which two check nothing, five spellings
of one policy. v2 rebuilds the internals on the model v1 arrived at, and is
held to v1's output over the whole fleet while it does so (§14).

**How this document relates to v1's `DESIGN.md`.** That file interleaves
three things: the rules, the findings about conda-forge the rules rest on,
and the record of how each rule was reached. v2 keeps them apart.

- **This file is the rules.** It states what swage does in the terms the
  code uses. Where a rule's justification lives in v1, it cites the section
  and does not restate it.
- **`docs/conda-forge.md` is the findings**: the facts about conda-forge
  that hold whether or not swage exists. They come from v1 §2, §3.3.4,
  §3.3.6, §5.2 and §5.2.2, verbatim where the wording was already careful.
- **v1's `DESIGN.md` is the decision log**, frozen at the `1.0.0` tag as
  `docs/design-v1.md`. Every `v1 §n` below points into it. It is not
  extended: a decision made during v2 is a paragraph in §16 and a commit
  message.

A reader who has never seen v1 reads §1, §2 and §9 and knows what swage
does. A reader who wants the argument follows the citation. Rationale that
belongs in this file sits in a block like this one, below the rule it
explains, so a reader scanning for rules can skip it:

> **Why:** the rules are what the code is checked against; the argument is
> what a reviewer checks the rules against. They are read at different times.

Open questions are in §17.

---

## 1. The model, in one page

Carried over from v1 with two additions: the version-independent row of the
second heading's table, and the last sentence under the third heading.

### The subject: a recipe, against what its upstream release declares

swage reconciles the dependencies a recipe states against the dependencies
the release it packages declares. Everything else — formatting, the test
matrix, the entry points, the merge machinery — serves getting that change
reviewed and landed.

**Where upstream's declaration lives is a per-feedstock fact, and config
names it** (§5). A family or feedstock says `source: github` with a tag and
a path, `source: archive` with the file to read inside it, `source: esmf`,
`source: cmake`, `source: manual` with the paths a person reads, or
`source: none`. Five readers exist: a `pyproject.toml` in a git tag, a
sdist's core metadata, a wheel's `METADATA` as a fallback, ESMF's makefiles,
and a CMake project's `CMakeLists.txt` (§6).

**A feedstock that does not package a Python distribution still has an
upstream declaration.** Where no reader exists, that is a gap in what swage
can read, not a boundary on what it covers (v1 front section). Such a
feedstock reports that it was not read, in those words.

**A build-system reader answers "which packages, and where does upstream say
so", not "which versions".** A `CMakeLists.txt` cannot state a version
bound. Silence from such a reader is not upstream declining to constrain a
package, and the recipe's own bound stands (v1 HANDOFF, `states_versions`).

### The build model is a property of each output, not of the fleet

An output declares how many artifacts it produces, and how upstream's
environment markers translate follows from that.

| Output | Artifacts | A `python_version` marker | A `sys_platform` / `platform_machine` marker | `python_min` | Python test matrix |
|---|---|---|---|---|---|
| `noarch: python` | **one**, installed on every Python from `python_min` up | collapses: one line that must hold across the whole range | stops: every way to express it is a packaging decision (v1 §3.3.4) | required; from the recipe or `.ci_support` (v1 §3.3.3) | conda-smithy's latest-Python rule applies (v1 §3.7) |
| `noarch: python` with several `python_min` values | **one per range**, from each `python_min` up to the next | collapses, inside each range | stops | one per variant; the lowest is the floor (§16) | the rule applies |
| `noarch: python` with `noarch_platforms` | **one per platform** | collapses, inside each artifact | translates to `if: win` where the artifacts differ | required | the rule applies |
| `version_independent` | **one per target**, installed on every Python from `python_min` up | collapses, inside each artifact | translates: `if: win`, `if: not (win and arm64)` | required | the rule applies |
| architecture-specific, with Python | **one per Python per target** | translates: `if: match(python, "<3.13")` | translates: `if: win`, `if: not (win and arm64)` | not stated; its absence is not an error | the variant list is the matrix |
| architecture-specific, no Python | one per target or variant | — | — | — | — |

There is no other row. One output that builds both an arch and a noarch
package is refused before planning starts (v1 §3.3.5), and so is one that
chooses whether it is version-independent (§16).

**Collapsing and translating are the same fidelity rule under different
constraints, and in v2 they are the same code.** Every declaration is
evaluated on a grid of (Python minor, build target) cells. An output's build
model says which cells form one artifact. Within an artifact the answer must
hold on every cell; across artifacts the recipe says what differs. One
artifact is the noarch collapse. One artifact per cell is the arch
translation. One artifact per platform is `noarch_platforms`, and one per
range of pythons is several `python_min` values. §9.3 is the
algorithm.

**Read per output, never per feedstock.** conda-smithy scopes `noarch` per
output and so does swage.

### What swage writes, and what it never authors

Five regions of a recipe, and nothing else:

1. **requirements sections** — the lines and the comments swage renders
   around them, and a package conda-forge has replaced, under its new name
   (§9.6);
2. **the python test matrix** in `tests` (v1 §3.7);
3. **`build.python.entry_points`**, from the scripts the release declares
   (v1 §3.3.15);
4. **`context.python_min`**, raised to the oldest minor upstream's
   `requires-python` allows where that is above it, and removed where
   conda-forge's own floor covers it (§16);
5. **an arch output's python floor in `build.skip`**, a
   `match(python, "<3.11")` condition raised where upstream's
   `requires-python` excludes a Python `.ci_support` builds (§16).

Under `source_versions: auto` alone, also the `context` entry and `sha256` of
a second source whose version a sibling release's exact pin dictates (v1
§3.6.5). That is the one hash swage authors rather than checks.

It never authors: the bot's `version` or `sha256`, a new output, a
`run_constrained` entry, a Python floor upstream does not state, a build variant, or
anything in `conda-forge.yml` but what a v0→v1 migration needs and the one
line config names a feedstock for, `bot.inspection` (§5.3). Each is a
packaging decision no metadata contains, and the one line is made in config,
by name. The list is the boundary that lets an unattended tool be
trusted.

### Nothing merges by accident

swage pushes a commit, and conda-forge's automerge decides. The `automerge`
label is not a trigger — a CI run is — so the push comes strictly before the
label, and a label applied after CI has finished does nothing. The same
window is open on a pull request swage finds nothing to change in, and on a
blessed feedstock swage labels it there too. swage has no merge in it:
GitHub refuses a merge that re-renders `.github/workflows/`, and the
`workflow` scope was declined (v1 §5.2.2). A pull request that needs no
change and whose CI has finished is reported `READY TO MERGE` with a link,
and a person presses the button.

---

## 2. The contract: what v2 changes, and what it does not

### 2.1 Unchanged, and checkable

| | What is held constant | How it is checked |
|---|---|---|
| **Rendered recipes** | byte-identical to 1.0.0 over the whole fleet | `audit --all --cached` against the reference sweep (§14) |
| **Outcomes** | the same feedstock lands in the same bucket, under §11.2's renaming | the same replay, outcome column |
| **`config/`** | every file is read unchanged; every key keeps its meaning | the replay reads the committed tree |
| **The GitHub read surface** | the same `gh api` calls, in the same argv form | v1's `~/.cache/swage/reads/` replays under v2 |
| **`run.json`** | v2 reads every run v1 wrote | `swage explain` and `swage trust` over the 580 recorded runs |
| **Commands and flags** | `scan`, `update`, `status`, `audit`, `migrate`, `explain`, `draft`, `trust`, `completion`; `-f`, `-m`, `--all`, `--dry-run`, `--migrate`, `--cached` | the CLI tests |
| **The corpus** | `tests/corpus/` reproduces | the golden tests |
| **Safety rules** | `CLAUDE.md`'s list, every item | review |

### 2.2 Changed

- **One plan algorithm** for markers, over a grid (§9.3), replacing
  `reconcile`, `split_by_environment` and `split_by_platform`.
- **An `Output` value** carries the build model and everything derived from
  it (§9.1), replacing the parameters threaded through `plan_section`.
- **Findings replace gates** (§9.7). A check is a row in a table; a failure
  is a `Finding` with a kind, a subject, what was found and what to do. The
  `G`-numbers go, in code and in `run.json`; a table maps them when reading
  v1's runs.
- **One record type** (§11.1), produced where the decision is made,
  replacing the plan/`consider`/`report` triple and `build_record`'s twenty
  parameters.
- **Thirteen outcomes** with a `reason` field, from seventeen (§11.2).
- **One policy vocabulary** for the proving-period keys (§5.3).
- **Writing for readers** as a stated rule with a test (§3).
- **Compatibility shims dropped**: `--execute`, and the `merge-ready` /
  `ready-to-merge` pair (§11.2).
- **Shell completion** by callback (§12.3), once the CLI imports in under
  100 ms.
- **`migrate/` frozen**, not rewritten (§13).

### 2.3 Not changed

The `recipe` layer, the `names` resolver, the five readers, `forge`'s GitHub
and git code, and the formatter's ordering rules carry over close to as-is.
They are small, they are right, and each has a corpus behind it. The rewrite
is of the middle — plan, verdict, record — and of the vocabularies those
three share.

---

## 3. Writing for readers

This section governs everything a person reads that swage produces: the
comment on a feedstock pull request, the commit message swage writes, a
finding's sentence, the terminal summary, `explain`, and the `draft`
workbench. It also governs this document. `CLAUDE.md` and
`.claude/skills/` apply the same rules to what agents write in swage's own
repository — pull request descriptions, reviews, plans — and are not
repeated here.

The rules are Polaris's (`AGENTS.md`, "Writing for human readers", and its
`.claude/skills/`), adopted whole. So are its numbers.

> **Why:** the numbers have to come from somewhere, and not from here.
> Nearly every word in this repository was written by an agent, so swage's
> own medians describe the problem. Polaris's were measured over colleagues'
> writing from 2023 and 2024, before any agent wrote there.

### 3.1 The rules

- **Lead with the answer.** The first sentence says what happened or what to
  do. Setup and evidence go last.
- **One point per paragraph, and few paragraphs.** Say each thing once.
- **Do not narrate the mechanism.** What swage did and where to look; not
  the chain of rules that got there. The mechanism is in this document.
- **Cut clauses that qualify rather than inform**, and any sentence whose
  only job is to justify the one before it.
- **Backticks for what a reader would type or grep**, half as often as
  feels natural. A code block holds an artifact swage did not write — a
  recipe line, an upstream declaration — never authored prose.
- **One comment, one decision.** A comment names what is outstanding on
  this pull request. Anything still true after it merges is config, not a
  comment.
- **The two halves stay apart.** What is wrong is said in terms of the
  recipe and upstream, and is publishable. What to do about it names config
  keys in swage's repository, and is printed only by swage's own surfaces
  (v1 §3.3.10, §5.4). The rung is the same rule: a published sentence says
  what swage did and who acts next, never which key decided it.
- **Nothing a reader has to research.** No design shorthand, no `G6`, no
  key name from a file the reader cannot open, in anything published
  (`CLAUDE.md`).
- **Written as its author would write it.** Everything pushed to GitHub
  appears under the maintainer's account, so it is about the work, never
  about who asked for it (`CLAUDE.md`).
- **Said once.** swage does not post a comment a pull request already
  carries word for word. Bodies are compared rather than the trailer looked
  for, so a pull request whose situation has moved still gets the comment
  that now applies.
- **Signed.** Every comment swage posts ends with one trailer line naming
  the tool and linking it. It replaces v1's "link on first mention". The
  line says who posted the comment, not how far to trust it: the body says
  that, by naming who merges.

  ```
  ---

  *Posted automatically by [swage](https://github.com/xylar/swage) on @xylar's behalf.*
  ```

  > **Why:** the trailer used to end "generated, not reviewed; please check
  > it accordingly", after Polaris's signature for unreviewed agent prose.
  > On a pull request swage had labeled for automatic merging, that asked
  > for the review the label had just said was not needed. swage's wording
  > is templated and tested; what no person saw is this one change, and
  > "automatically" says so. How much checking it needs depends on the
  > feedstock's rung, which the body states.

- **Source docstrings cite; they do not restate.** A docstring says what
  the function does and names the section of this document that governs it.
  It does not restate the rule, its history, or the feedstock that forced
  it. That belongs in the section and in the commit that acted on it.

  > **Why:** v1's `src/` is 26,500 lines, of which 10,200 are docstrings
  > and comments — most of them the design, restated at every call site.
  > Polaris exempts code comments from its rules; this is the case its
  > numbers do not reach.

### 3.2 Calibration

Polaris's measured figures, as targets for swage's surfaces:

| surface | target | Polaris measured (human, 2023–24) |
|---|---|---|
| pull request comment, without its findings list or trailer | ≤ 55 words | review bodies: 14 words median, 55 at the 90th percentile |
| one finding's `said` half | one sentence, ≤ 32 words | inline review comments: 22–32 median |
| the sentence beside a feedstock in the terminal | ≤ 12 words | — |
| commit message swage writes: subject | ≤ 60 characters, imperative | — |
| commit message swage writes: body, without its lists | ≤ 62 words | pull request descriptions: 27 median, 45–62 at the 75th |
| this document | 20 words per sentence; no hedging phrases | Polaris's two design documents: 28 and 30, with 6 and 16 hedges |

The hedging phrases: "worth noting", "not an accident", "deliberately",
"exactly", "precisely", "on purpose", "the whole point", "this is not a
stylistic preference". v1's `DESIGN.md` has 187 of them at 34 words per
sentence.

### 3.3 The test

The comment, the findings and the terminal lines are rendered over the
corpus and every recorded run, and a test asserts the budgets above. A
message that outgrows its budget fails `pixi run check` where it is
rendered, not in review. A code span counts as one word, whatever is inside
it (`run/budgets.py`).

`tests/test_wording_budgets.py` plans the corpus and measures the terminal
line, both comments and the commit message; the corpus plans cleanly, so a
finding's sentence is measured where the checks are tested and, for the
config reasons a `recheck` publishes, over `config/`. `scripts/budgets.py`
measures the recorded runs, which the tests cannot ship; a v1 run has a
check's findings joined and cannot be measured.

> **Why:** the same reason the fleet sweep exists. Every layer so far shipped
> with defects its tests did not catch and a run over real data did; wording
> is a layer.

### 3.4 This document

Normative statements come first in a section and stand alone. Rationale is
in a **Why** block below, which a reader can skip. A principle is stated
once and cited by section afterwards. Rejected alternatives are in §16,
cited from where they apply, and are not re-argued in place. Open questions
are in §17.

---

## 4. Layers

```
swage/
  config/    the quirks database: schema, layering, loading           §5
  upstream/  readers: a release -> Declaration                         §6
  recipe/    recipe.yaml <-> Recipe; the splice writer                 §7
  names/     an upstream name -> a conda-forge name, with provenance   §8
  plan/      Output x Declaration x Recipe x Config -> Plan            §9
  forge/     GitHub reads (recorded, replayable) and writes            §10
  run/       the Record; run.json; the renderers                       §11
  cli/       the commands                                              §12
  migrate/   v0 -> v1, frozen                                          §13
```

Dependencies point downward only. `run/` depends on `plan/` and `forge/`;
`cli/` on everything; nothing depends on `cli/`. `names/` is v1's
`mapping/`, renamed because a `dict` is also called a mapping.

The layering is v1's. What changes is inside `plan/` and `run/`, and the
boundary between them: v1 has `plan/` produce a `RecipePlan`,
`cli/consider` wrap it in a `PlannedRecipe`, and `report/build` translate
both into a `FeedstockRecord`. v2 has `plan/` produce a `Plan` and `run/`
produce a `Record` from it, in one function with one signature.

---

## 5. `config` — the quirks database

### 5.1 What does not change

Every key in v1 §4 and `config/schema.py` keeps its name, shape and meaning:
`feedstock`, `family`, `match`, `trust`, `upstream` (six sources),
`extras_as_outputs`, `outputs[].run` (`core`, `extras`, `from_extras`,
`skip`), `name_map`, `recipe_owned`, `add_requirements`,
`temporary_requirements`, `constraints`, `temporary_constraints`,
`overruled_constraints`, `not_packaged`, `embedded_extras`, `retire`,
`built_everywhere`, `variant_conditions`, `run_constraints`, `unmaintained`,
`removals`, `dynamic_dependencies`, `test_matrix`, `source_versions`,
`entry_points`; the `defaults.yaml` keys `default_build_requires` and `pure_python_build_tools`;
`trust.yaml`'s batches; `name-map.yaml`, `cmake-map.yaml`, `link-map.yaml`.
v2 adds `grayskull`, with `grayskull.yaml`'s batches (§5.3), and
`outputs[].run.exclude` (§9.5).

The validators stay (v1 §4): `reason:` required on every override,
`not_packaged`, `exclude`, `built_everywhere`, `variant_conditions`, trust
batch and grayskull batch; a
name in at most one of the three constraint keys; extra names PEP 685
normalized; an extra in at most one of `extras` and `skip`.

### 5.2 Layering, stated once

| Rule | Keys |
|---|---|
| **most specific wins**, whole value | `trust`, `upstream`, `extras_as_outputs`, `removals`, `dynamic_dependencies`, `test_matrix`, `source_versions`, `unmaintained`, `grayskull` |
| **most specific wins, per entry** | `name_map`, `outputs`, `constraints`, `temporary_constraints`, `overruled_constraints`, `not_packaged`, `built_everywhere`, `run_constraints`, `embedded_extras` |
| **union across layers** | `recipe_owned.*`, `add_requirements`, `temporary_requirements`, `variant_conditions`, `retire` |

Layers, least specific first: `defaults.yaml`, the matching family, the
feedstock's own file. `trust.yaml` supplies `trust` for a feedstock whose own
file does not state it (v1 §5.4), and `grayskull.yaml` supplies `grayskull`
the same way; stating either in both places is refused. The loader is generated from this table.

### 5.3 One policy vocabulary

- **`trust: never | propose | auto`** — what may happen to a change every
  check accounted for, and at `never` whether swage writes to the feedstock
  at all (§9.8). The three rungs are v1's.
- **`review | auto`** for every proving-period policy: `removals`,
  `dynamic_dependencies`, `test_matrix`, `source_versions`. `review` holds
  the feedstock for a person; `auto` treats the change as ordinary. Under
  `source_versions: review` the hold is `self-conflict`, and swage makes no
  edit: §1 says it authors the entry under `auto` alone (v1 §3.6.5).
- **`grayskull: hint`** — switch the feedstock's `conda-forge.yml` from
  `bot.inspection: update` to `hint`, in a commit of its own on the next bot
  pull request swage pushes to (§9.8). Under `update` the bot rewrites the
  requirements swage reconciles from a recipe rattler-build generates, and a
  merge on green CI takes that reading over upstream's; under `hint` it
  lists the same differences in its pull request's description. Every older
  spelling is switched too: `update-grayskull` and `update-all`, and
  `hint-grayskull` and `hint-all`, which the linter refuses. Named per
  feedstock, like a rung, and never by a family. One value, because going
  back is a person's decision, and swage does not undo it (§9.8). Refused
  beside `trust: never`, where swage writes nothing. The key is named for
  the setting it first replaced. On a feedstock config does not name, swage
  still respells what the linter refuses as the value the bot reads it as:
  `hint-grayskull` and `hint-all` as `hint`, `update-grayskull` and
  `update-all` as `update` (§9.8, §16).
- **`entry_points: reconcile | manual`** — whether an output's list is kept
  in step with upstream or is conda-forge's own (v1 §3.3.15). Not a proving
  period: there is nothing to promote.

This is the one config edit v2 needs, and it is a commit of its own:
`dynamic_dependencies: trust` → `auto` in the 22 files that carry it, after
the loader has learned the new spelling. The loader accepted the old
spellings, `trust` and `source_versions: never`, with a note in the terminal,
through 2.0.0; from 2.1 they are refused like any other unknown value.

> **Why:** v1 has `never|propose|auto`, `review|auto`, `review|trust`,
> `review|auto` and `never|auto` for what is one idea in four places and a
> different idea in one.

### 5.4 Loading

`ConfigTree` reads all of `config/` once, validates every file, and
answers `for_feedstock(name) -> FeedstockConfig` by §5.2. A
`FeedstockConfig` is frozen and records the files that produced it
(`config_layers` in the record). An unknown key is refused. That is the
opposite of `run.json`'s rule (§11.1): a typo in config is something a person
should hear about at once.

---

## 6. `upstream` — readers

### 6.1 The `Declaration`

One value, whatever read it:

```python
@dataclass(frozen=True)
class Declaration:
    name: str                       # the distribution or project name
    version: str | None
    source: str                     # archive URL, or repo@tag
    declared_in: str                # file(s) inside it, joined by " + "
    requires: tuple[Requirement, ...]        # runtime, in source order
    extras: Mapping[str, tuple[Requirement, ...]]   # PEP 685-normalized keys
    build_requires: tuple[Requirement, ...] | None  # [build-system] requires; None = absent
    python: str | None              # requires-python
    scripts: Mapping[str, str]      # console and gui scripts, name -> target
    dynamic: bool                   # PEP 643 Dynamic: Requires-Dist
    states_versions: bool           # False for esmf and cmake
```

`Requirement` is `(name, specifier, marker, raw)`, with the original text
kept for every message. Source order is preserved and nothing is collapsed;
collapsing is the planner's decision (v1 `upstream/model.py`).

### 6.2 The reader protocol

```python
class Reader(Protocol):
    def read(self, config: UpstreamConfig, fetch: Fetch) -> Declaration: ...
```

Five implementations, selected by `upstream.source`. `manual` and `none`
produce no `Declaration` and short-circuit to the `not-read` outcome when
config is read (v1 §3.6.8). Each reader's rules are v1's:

| `source` | reader | rules |
|---|---|---|
| `archive` (default) | sdist: `pyproject.toml` + `PKG-INFO`, each half from whichever can state it; a top-level `setup.cfg` where there is no `PKG-INFO`; wheel `METADATA` as fallback | v1 §3.6, §3.6.2, §3.6.3, §3.6.4; §16 |
| `github` | `pyproject.toml` at a tag and path in a monorepo | v1 §3.6 |
| `esmf` | ESMF's makefiles joined with the feedstock's build script | v1 §3.6.6 |
| `cmake` | `find_package` under the guards swage can read, with `cmake-map.yaml` | v1 §3.6.7 |
| `manual` | none; the named paths are checked to exist where the archive can be fetched, and one that does not is `declaration-moved` (§16) | v1 §3.6.8 |
| `none` | none; the config says what the feedstock builds | v1 front section |

A `setup.cfg` is read only at the archive's top, only where the archive has
no `PKG-INFO` and no readable `[project]` table, and only where it names a
project under `[metadata]`; a file holding tool settings alone is not a
declaration. Values split as setuptools splits them. `[build-system]` still
comes from `pyproject.toml`. A `setup.py` beside it that mentions
`install_requires`, `extras_require`, `python_requires` or `entry_points`
refuses the read, since `setup()` would then add to what the file states.

The `cmake` reader is 1,000 lines of three-valued CMake condition
evaluation serving 15 feedstocks. It carries over behind the protocol. It is
the one module where a plugin boundary is justified if a sixth reader
arrives.

The `-D` flags come from the feedstock's build scripts: `recipe/build.sh`,
and Windows's `recipe/build.bat` or `bld.bat` where there is one, or the
names `upstream.scripts` gives. Where Windows has a script, the tree is
walked once with each set of flags. A requirement both walks reach is
unconditional, and one only a single walk reaches carries
`sys_platform == "win32"` or its negation, which the grid writes as
`if: win` or `if: unix` (§9.3).

> **Why:** a feedstock that turns on one codec for Unix and another for
> Windows declares each on one platform only. Reading the Unix script
> alone, as v1 did, said Windows needed the Unix codec. `g2clib` is the
> case: OpenJPEG on Unix and Jasper on Windows, chosen in
> `build_linux.sh` and `build_win.bat`.

### 6.3 Scripts

New in 1.0.0 (v1 §3.3.15). `scripts` is read from `[project.scripts]` and `[project.gui-scripts]`;
from `[tool.poetry.scripts]` and `[tool.flit.scripts]` for the backends that
predate PEP 621; and from `entry_points.txt` in a sdist's `.egg-info` or a
wheel's `.dist-info`. The declaration comes first, then what the backend
computed from it, the rule `_reconcile_sources` applies to the version.
`PKG-INFO` and `METADATA` never carry scripts. The planner writes
`build.python.entry_points` from this field (§9.6).

### 6.4 The previous version

Removal classification (§9.5) needs the declaration for the version the
recipe reflects as well as the one being bumped to. It is read from the
recipe at the pull request's base commit, through the same reader. For a
checkout (§12.1) it is read from the recipe on the feedstock's default
branch on GitHub, and only where that recipe is at an earlier version (§16).
A base still on `meta.yaml` is converted in memory first, since a conversion
rides along on the bump (§16). Where it cannot be read — a yanked release, a
deleted tag, a recipe the converter refuses — every removal is
`unclassified` (v1 §3.3.7).

---

## 7. `recipe` — the document

Carried over. `Recipe` is a ruamel-backed model of a v1 `recipe.yaml` that
preserves every comment and every byte outside the regions swage owns.
`read_recipe` refuses a v0 `meta.yaml` by filename before parsing (v1 §3.1)
and refuses one output that chooses whether it is noarch (v1 §3.3.5) or
version-independent (§16). It
reads conditional entries, build strings in both spellings (`hdf5 * x_*`
and `hdf5 [build=x_*]`), and the `noarch_platform` templates by expansion
rather than evaluation (v1 §3.3.4).

The writer splices. It replaces the line ranges of the regions §1 names and
leaves every other byte alone. That is an invariant with a test, not a gate.
v1's G5 is true by construction in code, whatever its design says about it
being checked; v2 asserts it over the corpus in the writer's tests and drops
the gate.

Regions, per output:

| region | path | planned by |
|---|---|---|
| requirements | `requirements.host`, `requirements.run` (and per output) | §9 |
| python test matrix | `tests[].python.python_version` | §9.6 |
| entry points | `build.python.entry_points` | §9.6 |
| second source version | `context.<name>_version`, that source's `sha256` | v1 §3.6.5, under `source_versions: auto` |
| replaced package | a line in any requirements section | §9.6 |

`build` requirements are never planned, though a replaced package is
renamed there (§9.6). A cross-compilation block that
repeats a `host` line is kept in step with the line it copies (v1 §3.3.6.1).
A name it does not repeat is a finding, not an edit (§9.7).

---

## 8. `names` — resolution with provenance

Carried over from `mapping/` unchanged in behavior. Five layers, first match
wins: the feedstock's `name_map`, its family's, `config/name-map.yaml`,
identity against conda-forge's `channeldata.json`, unresolved. The grayskull
mapping sits between the global map and identity (v1 `forge/index.py`).
Every answer carries `(conda_name, layer, exact)`. An inexact or unresolved
answer is the `unresolved-name` finding, which withholds the push (§9.7).

For a CMake declaration the map is `cmake-map.yaml` and the identity layer
is skipped: a `find_package` name is not a conda name.

---

## 9. `plan` — the core computation

### 9.1 The `Output`

Everything the build model implies is computed once per output, before any
requirement is looked at, and passed as one value:

```python
@dataclass(frozen=True)
class Output:
    name: str                      # what a report calls it; the package, or a staging label
    package: str | None            # what config's `outputs` matches; None for a staging output
    noarch: bool
    version_independent: bool
    artifacts: Artifacts           # ONE | PER_PYTHON_MIN | PER_PLATFORM | PER_TARGET | PER_CELL
    pythons: tuple[int, ...]       # minors in the universe (§9.2)
    targets: tuple[Target, ...]    # (platform, machine) in the universe
    python_floor: PythonMin | None # from context.python_min or .ci_support, and which; not arch
    python_ceiling: Version | None # from the recipe's own `python <X`
    pinned: frozenset[str]         # variant keys .ci_support covers (v1 §3.3.6)
    cross_compiled: bool           # has a build_platform != target_platform block
    core: bool                     # draws upstream's runtime dependencies
    extras: tuple[str, ...]        # extras drawn whole, in config's order
    from_extras: Mapping[str, frozenset[str]]   # packages drawn from an extra
    excluded: frozenset[str]       # packages config leaves out of `run`
    sections: tuple[RequirementsBlock, ...]     # the blocks swage plans: host, run
    ranges: tuple[int, ...]        # PER_PYTHON_MIN: the minor each range starts at
```

The `Universe` of §9.2 is a property of the `Output`, and so is the floor:
asking a noarch or version-independent output with no floor for either is
the stop.

Derivation, per output:

- `noarch` is the output's `build.noarch == python`.
- `version_independent` is `build.python.version_independent == true` on an
  output that is not noarch.
- `artifacts` is `PER_PLATFORM` where the output is noarch and more than one
  platform appears among the feedstock's rendered variants;
  `PER_PYTHON_MIN` where it is noarch and the rendered variants' names
  carry more than one `python_min`; `ONE` where it is noarch otherwise; `PER_TARGET` where it is version-independent;
  `PER_CELL` otherwise.
- `pythons` is every minor from `python_floor` to `python_ceiling` for a
  noarch or version-independent output, and the minors `.ci_support`
  renders for an arch one. All minors where it renders none, which is a
  feedstock with no Python in it.
- `targets` is conda-forge's build targets, never the feedstock's rendered
  subset (v1 §3.3.4): `linux` × `{x86_64, aarch64, ppc64le, s390x}`, `osx`
  × `{x86_64, arm64}`, `win` × `{AMD64, ARM64}`. Except on a `PER_PLATFORM`
  output, whose targets are the platforms it renders: each is an artifact,
  and a platform it does not render has none.
- `python_floor` is required for a noarch or version-independent output, and
  its absence is a stop. On `PER_PYTHON_MIN` it is the lowest `python_min`,
  and each range runs from one `python_min` to the next. Several
  `python_min` values on a version-independent output, or beside more than
  one platform, are a stop.
  For an arch output it is not stated and its absence is not an error
  (v1 §3.3.3).
- `excluded` comes from `outputs[package].run.exclude`.
- `core`, `extras`, `from_extras` come from `outputs[package].run` and
  `extras_as_outputs`; `core: true` and no extras for an output config does
  not mention. Such an output whose `run` pins, unconditionally, a sibling
  built from the same release that takes core gets `core: false` instead
  (§16). `host` attribution ignores `core` (v1 `plan_section`).
- `sections` is the output's `host` and `run` blocks, those it has, in that
  order. `build` is read for `cross_compiled` and for the copies `_mirrors`
  keeps in step, and never planned (v1 §3.3.6.1).

> **Why:** a condition written against the fixed target set survives the
> feedstock gaining a platform. Explaining a build backend that is there and
> adding one that is not are different acts, so `host` ignores `core` for the
> first and honors it for the second.

### 9.2 The universe and the grid

A **cell** is one build: a Python minor and a target. The **universe** of an
output is `pythons × targets`. A **marker** is evaluated at a cell with
`python_version`, `python_full_version` at patch `.0` and `.99`, the
platform's `sys_platform`, `platform_system` and `os_name`, and
`platform_machine`.

Before evaluation, per declaration:

1. `platform_python_implementation` and `implementation_name` are resolved
   for CPython and folded away (v1 §3.3.4). A declaration gated *on* PyPy
   reaches no cell and drops out in step 4.
2. Where `built_everywhere[name]` is set, platform and machine comparisons
   are taken as true and erased (v1 §3.3.4.1). The raw text is kept for
   messages.
3. A marker that holds at one patch release of a minor and not another is
   **inexpressible**, and a stop (v1 §3.3.1.1).
4. A declaration active in **no cell** of the universe is dropped before
   anything is refused or rendered, and recorded as out of range for the
   removal step (v1 §3.3.7).

### 9.3 One rule: the artifact's constraint, and what differs between them

The output's `artifacts` groups cells:

| `Artifacts` | one artifact is | varies over |
|---|---|---|
| `ONE` | every cell | nothing |
| `PER_PYTHON_MIN` | every cell from one `python_min` up to the next | `python_min` |
| `PER_PLATFORM` | every cell of one platform | platform |
| `PER_TARGET` | every cell of one target | platform, machine |
| `PER_CELL` | one cell | python, platform, machine |

For one requirement name with declarations `D` after §9.2:

**Within an artifact `A`:**

5. `asked(A) = {d ∈ D : d is active in some cell of A}`. Empty means the
   package is not asked for in `A`.
6. For each axis `A` spans — Python for `ONE`, `PER_PYTHON_MIN`,
   `PER_PLATFORM` and `PER_TARGET`; platform and machine for `ONE` and
   `PER_PYTHON_MIN`; machine for `PER_PLATFORM`; none for `PER_TARGET` or
   `PER_CELL`:
   - **Python axis: collapse.** A `d` active on some cells of `A` and not
     others binds on every cell (v1 §3.3.1), and a note records why
     (step 8).
   - **Platform or machine axis: stop.** A reachable `d` whose marker names
     the axis is refused, before any artifact is looked at. Every expression
     of it is a packaging decision (v1 §3.3.4). The message names the
     output, because a feedstock can hold both build models.
7. `constraint(A)` is the intersection of the specifiers of `asked(A)`, with
   `~=` spelled out first (v1 §6), then intersected with config's
   `constraints[name]` or `temporary_constraints[name]` where one exists,
   the second only while the recipe still has the bound (§9.5).
   Where step 2 erased a marker and two declarations now describe the same
   cells, the **widest** survives (v1 `reconcile.widest`). An empty
   intersection is a **contradiction** and a stop, unless
   `overruled_constraints[name]` names the bound one artifact states. That
   bound *replaces* upstream's, must be satisfiable with at least one of
   them, and is an error where no contradiction arises (v1 §3.3.2.1). A
   contradiction between upstream and a config `constraints` entry is
   reported apart from one within upstream, because the fix is in a
   different file.
8. `note(A)` names the declarations the binding floor, ceiling and
   exclusions came from, in v1 §3.3.1's wording, where those are among the
   ones step 6 collapsed: active on some cells of `A` and not others. One active on
   every cell of `A` is unconditional there and is not named, whatever its
   marker says. Where step 7 overruled, the note is the overruled sentence.
   A `PER_CELL` artifact chooses nothing, so its note is empty.

**Across artifacts:**

9. Group artifacts by `(constraint, asked?)`. One group: one plain line, or
   no line where nothing asked (which step 4 already made out-of-range).
10. Several groups: one entry per group, conditioned on the axes the
    artifacts vary over. Runs of consecutive minors become
    `match(python, "<3.13")` / `">=3.13,<3.14"`. Groups of targets are
    named from the selector table, positive forms first and negated forms
    last; a group no selector names is a stop. Both axes are joined with
    `and` (v1 §3.3.4). Two groups partitioning the universe, both asked, are
    one entry with `else:` (v1 §3.3.1.1). A group in which the package is
    not asked for produces no entry.
11. On `PER_PYTHON_MIN`, step 10's entries are not one per dependency.
    Every dependency whose ranges differ joins one entry with a branch per
    range, `python` first and then upstream's order, each range's note
    above its line in that range's branch. Two ranges are one
    `if: match(python_min, '>=3.14')` with `else:`; more are one entry per
    range. Each branch's `python` line is derived, never kept:
    `python >=${{ python_min }}`, capped below the next range's floor (§16).

That is all of v1's `reconcile`, `split_by_environment` and
`split_by_platform`, and the version-independent model v1 did not have.
They differ only in `artifacts`, and every rule above is stated once.

**The fidelity property, which is the test:** for every cell in the universe,
evaluating the rendered entries at that cell yields `constraint(A)` for the
artifact containing it, and `None` where not asked. It holds by construction
for `PER_CELL`; for the others it holds because the collapse widened
nothing. A property test over generated declarations checks it; the
corpus checks the wording.

### 9.4 Keys, ownership, and what a line is

Rules from v1 §3.3.6, as the code sees them:

- A requirement is keyed by **`(conda name, build string)`**, in either
  build-string spelling, held apart rather than normalized. `hdf5` and
  `hdf5 * ${{ mpi_prefix }}_*` are two requirements.
- **Recipe-owned** lines — name a function in `recipe_owned.functions`, or
  in `recipe_owned.names`, or a whole-dependency template naming a variable
  in `recipe_owned.variables` — are preserved verbatim, never resolved, and
  ordered first.
- **A `host` line naming a package `.ci_support` pins carries no version**,
  whatever upstream declares. `run` is not affected.
- **A line from a reader with `states_versions: false`** keeps the recipe's
  own bound, under whatever condition the reader's markers give it (§6.2).
- **A conditional entry swage did not derive is preserved whole**, and the
  names inside it are attributed one at a time. It goes only where config
  (`retire`, or a `variant_conditions` account) covers every name in it
  (v1 §3.3.7). An entry whose condition selects a build variant is explained
  by an unconditional upstream declaration only through `variant_conditions`
  (v1 §3.3.4).
- **An entry holding lines swage derives and lines it does not is split.**
  The derived lines leave it and the rest stay under the condition as one
  entry. Where an `else:` or a nested condition ties them together, the
  feedstock is refused instead (§16).
- **The `noarch_platform` templates** are read by expansion, kept as
  written, and the plan's own copy of the dependency is dropped. Never
  converted from one spelling to the other.
- **A template bound the recipe writes** (`pandas >=${{ x }}`) that renders
  to the planned bound stays a template (v1 `_kept_template`).
- **A comment a maintainer wrote belongs to the requirement below it** and
  travels with that requirement's key. A label repeating a header swage
  writes in the same section (`# pandas extra`, `# celery[redis]`) is
  dropped in the header's favor, and kept anywhere else (§16). A comment
  another maintainer wrote is never swage's, whatever its wording, and a
  rendering that loses one is withheld (§16). A trailing comment at the end of a
  section survives the section being rendered (v1 §6.1).

> **Why** the pinned `host` line carries no version: conda-build matches a
> `host` entry against a variant key, and an entry carrying a version fails
> to match. A bound there replaces conda-forge's pin rather than tightening
> it (v1 §3.3.6).

### 9.5 Attribution and removal

Unchanged from v1 §3.3.10 and §3.3.7. The vocabularies:

```python
Origin = Literal["upstream-core", "upstream-extra", "config-add", "recipe-kept"]
Fate   = Literal["kept", "retired", "upstream-dropped", "out-of-range", "never-upstream", "unclassified"]
```

Before any of it, an extra naming the project's own extras is expanded into
theirs, recursively and in place, unless `name_map` maps that exact
`pkg[extra]` key, which says the recipe depends on the output publishing it
(`wetterdienst[restapi]`). Read literally, SQLAlchemy 2.1's legacy extra
spellings made eleven metapackages depend on `sqlalchemy` (v1 §3.3.12).

Attribution, in order: recipe-owned; upstream core; a listed extra (whole,
through `from_extras`, or through an `embedded_extras` expansion); an
unlisted extra — a finding naming the extra, whose remedy is to list it and
not `add_requirements`; `add_requirements` or `temporary_requirements`;
nowhere — a finding whose remedy is `add_requirements` or dropping the line.
"In no upstream version" is said only where the previous version was read;
otherwise the finding says the line is not in this release (§16).

A temporary entry applies to a section only while a line there still enforces
its bound, inside a condition or out. A line enforces a bound when it admits
no version the bound rules out, and has its build string where it states one.
A constraint swage cannot read counts as enforcing it. Elsewhere the entry
adds, tightens and explains nothing. A looser line than a
`temporary_requirements` entry states is the recipe's own, and unaccounted
for; one looser than a `temporary_constraints` bound is reconciled to
upstream's. An entry no section it applies to enforces is a `stale-bound`
finding. `overruled_constraints` settles a contradiction in upstream and
applies whatever the recipe says (§16).

Removal: `upstream-dropped` and `out-of-range` are acted on under
`removals: auto` and held under `review`. `retired` and `excluded` are acted
on unconditionally, because config said what the line is. A line any of the
four removes is not also an `unaccounted` finding, which is about lines the
recipe keeps (§16). `never-upstream` and
`unclassified` are never removed: kept and reported. `not_packaged` keeps a
dependency out and is an error the day conda-forge packages it (v1 §3.2.3).
`outputs[].run.exclude` keeps one out that conda-forge does package: it is
not planned in that output's `run`, and a line for it is removed. `host` is
unaffected. A conditional entry goes only where `exclude` covers every
dependency in it.
An upstream extra that disappears is not a removal; it orphans an output,
which is a finding (v1 §3.3.11).

### 9.6 Ordering, the test matrix, and entry points

**Order.** A line the recipe has stays where it is, `python` and `pip`
included, and a changed constraint is written in place (§16). A new line goes:

- upstream-declared: after the line nearest before it in upstream's source
  order, else before the line nearest after it, else after the recipe-owned
  lines. Never between two lines the recipe states in one entry.
- conda-forge-only: last, alphabetized among the new ones.

Lines under a header or between markers swage writes are gathered, because
the comment describes every line it covers. An `embedded_extras` expansion
stands at the first of its lines the recipe has, else after its parent. An
extra's block (v1 §6) does the same, below the last line that is not an
extra's, and a conda-forge-only line may follow it. The entry of §9.3 step 11
stands where the recipe has `python`. Of several recipe lines that become
one, the first gives the place.

Clauses within a constraint: floor, ceiling,
exclusions in upstream's order, and an exclusion the floor or ceiling
already rules out is **dropped**. Comments swage writes: the collapse note,
the extra-block headers (v1 §6), and a caption on a
dependency whose expanded extra upstream already covers line for line (§16).

**Conditions are folded** once the section is ordered: adjacent entries
with the same condition and no `else:` are written as one, their lines in
order under one `then:`. Conditions match whatever their whitespace. A
section swage does not plan is not folded (§16).

**The python test matrix** (v1 §3.7): a noarch or version-independent output
whose `tests[].python` names only the minimum gains `"*"`, whatever `run`
caps `python` at. A test that also names another version, such as
`${{ python_check_max }}.*`, is complete and left as written. This is a port
of conda-smithy's `_python_tests_cover_latest` as of its #2653, not of the
hint text, without its exemption for a cap (§16). Held under
`test_matrix: review`.

**Replaced packages**: a requirements line, in any section, that is exactly
`pkg-config` becomes `pkgconf`, which conda-forge's linter asks for. A
bounded line is left as written. The rename is made before planning, as a
source-version correction is, and reported in the commit message, the
record and the armed pull request's comment (§9.8). No policy holds it
(§16).

**Entry points** (v1 §3.3.15): an output's `build.python.entry_points`
list is reconciled against `Declaration.scripts`, keyed by the script's
name. A moved target under the same name is a retarget and a name upstream
declares that the list lacks is an addition; both are upstream's own
declaration and are said as a note beside the verdict. A name the list has
that upstream no longer declares is a drop, and the `dropped-script` finding
holds it once (§9.7). Only a list already there is reconciled: an output
with no `entry_points` key is left alone and not remarked on. A list holding
an `if:` entry is reported, never rewritten. Where something changes, the
list is written in upstream's order; where nothing does, the recipe's order
and spacing stand. Where upstream cannot say — a sdist with no
`entry_points.txt` and no `[project.scripts]` — nothing is compared.
`entry_points: manual` takes a list out of reconciliation.

### 9.7 Findings

A check is a row; a failure is a value:

```python
@dataclass(frozen=True)
class Finding:
    kind: Kind          # one of the table below
    subject: str        # the line, the name, the extra, the output
    where: str          # "`esmf`'s `host` requirements", never a path
    said: str           # what is wrong, in terms of the recipe and upstream; publishable
    remedy: str         # what to do, naming config keys; swage's own output only
```

| `kind` | v1 | severity | when |
|---|---|---|---|
| `unaccounted` | G1 | holds | a line in the recipe has no provenance |
| `unresolved-name` | G2 | **withholds the push** | a name resolved inexactly or not at all |
| `unclassified-extra` | G3 | holds where a `skip` list is declared; a note otherwise | an upstream extra in neither `supported` nor `skip` |
| `orphaned-output` | G4 | holds | an output's extra disappeared upstream |
| `removal` | G8 | holds while `removals: review` | a line would go on swage's own reading |
| `computed-dependencies` | G10 | holds while `dynamic_dependencies: review` | PEP 643 `Dynamic: Requires-Dist` |
| `recheck` | G11 | holds | a temporary constraint, requirement or overruling bound, at every bump |
| `test-matrix` | G12 | holds while `test_matrix: review` | the matrix would change |
| `cross-build-copy` | G13 | holds | a `host` change on a cross-compiled output names a package its `build` block does not repeat and `pure_python_build_tools` does not cover |
| `self-conflict` | G14 | **withholds the push** | an output requires a package this recipe builds at a version it does not build |
| `dropped-script` | G15 | holds | a script the recipe lists that upstream no longer declares (v1 §3.3.15) |
| `floor-removal` | G16 | holds while `removals: review` | `context.python_min` at or below conda-forge's own floor would go (§16) |
| `unskipped-python` | G17 | holds | an arch output is built for a Python upstream excludes, and `build.skip` has no floor to raise (§16) |
| `others-comment` | G18 | **withholds the push** | the rendering would lose a comment another maintainer wrote (§16) |
| `stale-bound` | G19 | holds | a temporary constraint or requirement whose bound the recipe no longer has (§9.5) |

Dropped: G5, a writer invariant (§7); G7, the fact `unchanged` rather than
a check. G6 was never a check; it is the rung, and it enters the decision in
§9.8. Every kind has a plain-language title and a failure sentence in the
same table, and those are what every renderer prints. `run.json` carries
`kind`; reading a v1 run maps `G1`…`G15` through the second column; `G16` to `G19` are v2's. `said`
and `remedy` follow §3.

### 9.8 The plan and the decision

```python
@dataclass(frozen=True)
class Plan:
    recipe: Recipe                             # what was planned against
    upstream: RecipeUpstream                   # the release, or releases (v1 §3.6)
    outputs: tuple[Output, ...]
    sections: tuple[PlannedSection, ...]       # entries with provenance, per region
    test_matrices: tuple[TestMatrix, ...]
    entry_points: tuple[EntryPointChange, ...]
    findings: tuple[Finding, ...]
    rendered: str                              # the recipe as swage would write it
    conventional: str                          # the recipe with only the test matrices and replaced packages
    correction: Correction | None              # the recipe as read; what moved (v1 §3.6.5), what was replaced (§9.6)
    # and what the checks read beside the sections: unassociated constraints,
    # unaccounted extras, cross-compiled hosts, self-conflicts, the floor
    @property
    def read(self) -> str: ...                 # the recipe as read: recipe.text, or correction.read
    @property
    def unchanged(self) -> bool: ...           # rendered == read, byte for byte
    @property
    def reconciled(self) -> bool: ...          # a source version moved, or rendered != conventional
```

`plan_recipe` produces it, findings and rendering included, so no command
can push a plan without its findings or judge one unchanged without its
bytes. The recipe and the release travel with the plan because every
reader of it needs them beside it (§16).

A source version corrected under `source_versions: auto` is planned against
and is part of the change: `unchanged`, the record's diff and the commit
message all measure from the recipe as read, so a run whose only change is
the correction pushes it. The commit message lists what moved; the comment
does not, because it names what is outstanding (§3.1) and the move is in the
diff.

`Decision` is a pure function of `(plan.findings, unchanged, trust, ci)`
and of whether the subject is a pull request, where `unchanged` is
`plan.unchanged` with no switch to `hint` outstanding, and the
order is the precedence:

```
unchanged, holding finding present   -> NOTHING       needs-review, naming the finding
unchanged, no pull request           -> NOTHING       unchanged
unchanged, CI finished and green     -> NOTHING       path B; ready-to-merge
unchanged, CI running, trust: auto   -> LABEL         labeled
unchanged, CI running or unreadable  -> NOTHING       awaiting-ci
unchanged, CI failed                 -> NOTHING       needs-review, naming the check
changed, trust: never                -> NOTHING       needs-review, reason "trust: never"
changed, withholding finding present -> NOTHING       needs-review, reason "held back: <finding>"
changed, holding finding present     -> PUSH          needs-review, naming the finding; the comment carries the `said` halves
changed, no findings, trust: auto,
  build.skip raised                  -> PUSH          rerendering; the comment asks for the rerender (§16)
changed, no findings, trust: auto    -> PUSH + LABEL  automerge
changed, no findings, trust: propose -> PUSH          needs-review, reason "<n> lines changed"
converted from v0 in this run        -> PUSH          needs-review whatever the findings said (v1 §7)
v0, no pull request, nothing found   -> as above      needs-migration (v1 §8.2)
```

A feedstock with no pull request is one `audit` planned on its default
branch: nothing waits on CI, and its v0 conversion is one swage would make
rather than one it made. A finding survives the `needs-migration` floor.

**The label is what `trust: auto` grants, and pushing is not what earns
it.** A pull request swage renders byte for byte is one every check passed
against the text that would merge — the same claim swage makes about a
change it pushed, and a stronger one for whoever reads it, who has no diff
to check. What decides whether the label does anything is CI: conda-forge
dispatches automerge from status events, so a label placed while a run is
still to report merges the pull request on green, and one placed afterwards
is inert (`docs/conda-forge.md`). swage labels inside that window and
reports it outside.

An unread CI is not that window. Where swage did not ask, or could not tell
what had to pass, the pull request is `awaiting-ci` on every rung — arming
on a reading swage does not have is the one way this path could merge
something unchecked.

**Every decision that read a release says so on the pull request.** A
commit records that swage looked; where there is no commit nothing else
does, and half the pull requests swage reaches need no change. The comment
names the release and the file that declared it, because a maintainer
merging on the strength of it has no diff to read. Five of them: a change
pushed and armed, and the four whose recipe already matched -- CI green, CI
running and armed, CI running and left, and held by a finding. The last
carries its findings' `said` halves like a refusal's, and is the one
sentence that cannot say what CI did, because swage does not read CI where
a finding holds a feedstock (v1 §5.1). A comment is posted once (§3.1), and
which one is chosen after the label rather than before, since a label that
did not land changes which sentence is true.

**A comment on a push says the recipe matches the release only where that
is what changed.** The test matrices and a replaced package follow
conda-forge, not the release (§9.6). The armed comment names each with its
reason, and says "to match" the release only where `reconciled`; where it
is not, it says every requirement already matches. The comment leaving the
label off and the one asking for a rerender have no words to spare (§3.2):
where the push holds a convention, they say only that the recipe was
updated, and the commit says what (§16).

**The switch to `hint` is part of the change** (§5.3). Where
`conda-forge.yml` at the pull request's head says `update` or an older
spelling of it on a feedstock config names, or a spelling the linter
refuses on any feedstock swage writes to, the push carries one more commit,
after the recipe's, whose message is the reason. A recipe that already matches is
pushed for the switch alone and decided like any change: labeled on `auto`,
left on `propose`, withheld with the rest by a withholding finding. The
comment gains four words naming the switch rather than a second comment —
a clause, on a conversion — and the commit carries the why, because the
longest comment had five words to spare (§3.2). The edit is one line, checked by parsing
the file on both sides of it; a shape it cannot reach is a note for a person.
Where the file's history holds swage's switch and the file says `update`
again, somebody put it back, and swage leaves it with a note: that is a
decision, and not one swage argues with. A respelling is made whatever the
history says, since it changes nothing the bot reads. An audit plans no
switch, because nothing is pushed on a default branch.

What decides that a comment is owed is `plan.unchanged`, not the outcome. A
recipe that renders byte for byte is a reading worth recording whatever
else was found; one that does not is a change swage is refusing to push,
and the pushed comment already says that where anything is pushed at all.

`trust: never` is read before any of that and ends it: swage writes nothing
to such a feedstock, a comment included. The rung is on a feedstock whose
recipe is somebody else's to maintain, and a note under the maintainer's
name is a write like any other. What swage read is reported to whoever ran
it.

**A `run_constrained` entry upstream declares only under an extra gets a
comment of its own**, whatever else the run did. An extra's requirement is
conditional on asking for the extra and a run constraint is not, so
transcribing one into the other asserts what upstream never asserted, over
every environment holding the package. swage adds no such entry and removes
none — both are packaging decisions — so it says so and proceeds. The
comment is separate because it is about the recipe rather than this
release, it reads the same until somebody changes the recipe, and `_say`
posts it once. In config, `extra: null` says the bound tracks nothing
upstream and is silent; `extra: <name>` says which extra and is reported,
because naming a thing is not deciding about it; `keep` records the
decision and is the only way to quiet one. The argument lives in
`docs/config/names.md`, which the comment links, so what is published is a
page a reader can open rather than a key in a file they cannot.

Push strictly before label. Re-arm by removing and re-adding the label,
never by re-adding alone (v1 §2). A label failure after a successful push is
`needs-review` with the reason "pushed `<sha>`, but labeling failed: `<why>`
-- merge it yourself", which is what v1's `DEGRADED` heading told the reader.
A label failure with nothing pushed is `awaiting-ci`, whose line already
asks the reader for the label swage could not add.

> **Why** the rung decides one unchanged row and none of the others: it
> governs what may happen to a pull request, and the only unchanged row
> where anything can happen is the one with a CI event still to come. Once
> CI has finished the label is inert and swage cannot merge, so
> `ready-to-merge` and a failed check read the same on every rung (v1
> `outcome_for`).
>
> **Why** a pushed change with no findings is `needs-review` rather than v1's
> `proposed`: a person must look either way, and whether they approve a diff
> or answer a question is not a distinction they act on differently. The
> `reason` says which, and the record's empty `findings` list is what
> `swage trust` reads (§11.3).

---

## 10. `forge` — GitHub, recorded

Carried over. Everything is read through `gh api` from the pull request's
head and base commits — the recipe, `.ci_support`, `conda-forge.yml` and its
history, the CI checks — and nothing is cloned until there is a commit to push (v1 §3.5).
The clone is per run and never reused; the push names the bot fork's head
ref (v1 `forge/repo.py`).

**The read surface was frozen for the rewrite**, and is not now.
`ReadRecorder` keys its cache on the `gh api` argv, and the recorded sweeps
in the reference are what a change is measured against (§14). While the
rewrite was being verified no module changed which endpoint answers a
question, or how the argv is spelled. A change that does either now
re-records the reference live in the same pull request, so the next change
has a baseline to replay against.

Who last wrote each line of the recipe is one GraphQL `blame` query at the
same commit, made only where the recipe has a comment; it is a query, so
`ReadRecorder` keeps it like any read. A checkout blames its own history and
asks GitHub only who wrote each commit (§16).

CI verification is the port of conda-forge's own `automerge.py` rules with
its two departures toward refusing (v1 `forge/checks.py`). Discovery is by
the repositories org membership reaches, which takes in a feedstock whose
recipe lists a team the user is in (§16). Which pull request, when there
are several, is v1 §3.4.1.

---

## 11. `run` — the record and the renderers

### 11.1 One record

```python
@dataclass(frozen=True)
class Record:
    feedstock: str
    outcome: Outcome
    reason: str = ""                  # the sentence beside the name in the terminal (§3.2)
    notes: tuple[str, ...] = ()
    pull_request: int | None = None
    pull_requests: int = 0
    head: str = ""
    upstream: UpstreamRecord | None = None
    outputs: tuple[OutputRecord, ...] = ()     # name, artifacts, floor, pythons
    config_layers: tuple[str, ...] = ()
    sections: tuple[SectionRecord, ...] = ()
    findings: tuple[FindingRecord, ...] = ()   # kind, title, subject, where, said, remedy
    decision: str = ""                # the action: nothing, push or push-label (§9.8)
    pushed: str = ""
    inspection: str = ""              # what the push sets `bot.inspection` to (§5.3)
    merge_check: MergeCheckRecord | None = None
    stopped: str = ""
    # written beside run.json, not inside it
    rendered_recipe: str = ""
    current_recipe: str = ""
    declaration_diff: str = ""
```

One function produces it — `record(feedstock, outcome, plan=, decision=,
...)` — in the pipeline (§12.2), for every command. A planned feedstock's
record is the plan, the decision and what `act` did; a stop — a feedstock
swage could not read, or skips, or does not reconcile — has neither plan nor
decision, so the outcome and the sentence are arguments of their own (§16). It replaces v1's `PlannedRecipe` and
`build_record`.

`run.json` is `{schema, command, started, feedstocks: [Record...]}` with
`schema: 5`: v1's code had reached 4 by the time it was frozen, and the
number in the file is the one that has to be unique. Reading is permissive
and writing is closed (v1 §9): an unknown field is ignored; an unknown
outcome is kept verbatim, rendered in a bucket of its own, and counts as
needing a person. A v1 run (schemas 1 to 4) is read through a mapping:
`gates[].name` → `findings[].kind` by §9.7's table, one finding per failing
check because v1 joined a check's findings and the join is not reversible;
`detail` → `reason`; `recipe` and `python_min` → that many unnamed
`outputs` carrying that floor; outcomes by §11.2's table. A failing `G6` is
no finding, because the rung never was one. `decision` keeps v1's two words,
which every renderer prints as a sentence.

### 11.2 Outcomes

Sixteen, from seventeen:

| v2 | v1 | means |
|---|---|---|
| `merged` | `merged` | the pull request merged |
| `closed` | `closed` | closed unmerged; swage's work was not taken |
| `ready-to-merge` | `ready-to-merge` | no change needed, CI green — a person merges |
| `automerge` | `merge-ready` | pushed and labeled; conda-forge merges on green |
| `rerendering` | — | pushed a raised `build.skip` on a `trust: auto` feedstock, and asked conda-forge to rerender; the next update reads the rerendered head |
| `labeled` | — | no change needed and CI still running, on a `trust: auto` feedstock: labeled, so conda-forge merges on green |
| `awaiting-ci` | `awaiting-ci` | no change needed, CI still running, and the label is a person's to add |
| `committed` | — | `apply` committed the change to a local checkout with nothing found; a person pushes it (§12.1) |
| `needs-review` | `needs-review`, `proposed`, `degraded` | a person must look; `reason` says whether that is approving a diff or answering a finding, and `pushed` says whether a commit landed |
| `unchanged` | `unchanged` | no open bot pull request, so nothing to plan against |
| `skipped` | `archived`, `unmaintained` | nothing swage does could land; `reason` says which |
| `not-read` | `not-read`, `not-reconciled` | config says where the declaration is, or that there is none |
| `declaration-moved` | `declaration-moved` | `not-read`, and the declaration changed between releases or a named file is gone — needs a person |
| `needs-migration` | `needs-migration` | v0; rides along with `update --migrate` |
| `migrated` | `migrated` | converted and updated in one run |
| `failed` | `failed` | swage could not plan it; `reason` is the stop |

Exit code 1 is `{needs-review, declaration-moved, needs-migration, failed}`
plus any outcome this swage has no row for (v1 §9.1).

> **Why** `merge-ready` is renamed: it was one word-order away from
> `ready-to-merge` and meant the opposite thing about who acts. `automerge`
> is the label's name and says what was done.

### 11.3 Renderers

Every renderer renders a `Record` and recomputes nothing (v1 §9.2). Every
sentence they print follows §3.

- **terminal** — the grouped summary, one bucket per outcome, the reason
  beside each name, a link under every bucket whose content is "go and
  look". A feedstock named on the command line is always listed (v1 §9).
- **explain** — one feedstock's record in full: upstream, config layers,
  every line with its origin, every finding with both halves.
- **artifact** — `run.json` and the per-feedstock recipe, rendering and diff.
- **draft** — the workbench (v1 §8.1): `FINDINGS.md` with the metadata
  quoted back, and a `config.yaml` that pre-fills nothing a person has to
  decide.
- **trust** — which feedstocks the recorded audits say have earned a rung
  (v1 §8.4), reading v1 and v2 runs alike. v1 keys "approval was the only
  thing outstanding" on the `proposed` outcome; v2 keys it on a planned
  record whose `findings` list is empty. A v1 `proposed` maps to that.
- **the pull request comment** — `said` halves only, one per finding, the
  trailer from §3.1, written as its author would (`CLAUDE.md`).

`draft` and `trust` carry over close to as-is. They are large because they
quote, and quoting is their value.

---

## 12. `cli` — commands

### 12.1 The set

Unchanged: `scan`, `update [--migrate] [--dry-run]`, `status [--since]`,
`audit [--cached]`, `migrate`, `explain`, `draft [--apply] [--family]`,
`trust`, `completion`. Selectors `-f/--feedstock` (repeatable),
`-m/--family`, `--all` where it exists; a selector is required everywhere a
sweep would otherwise be implied (v1 §8). A name given with `-f` that has no
repository is `failed`, "no such feedstock" (§16). Exit codes `0`, `1`, `2`
(v1 §9.1).

Dropped: `--execute`, which has done nothing since `update` became the
writing gesture. Shell history that says it gets "unrecognized argument".

Added: `update --all`, which reads a bot pull request only where no earlier
update read it at its current commit (§16).

- An earlier reading is a record in a v2 `update` run that was not a dry
  run, naming the pull request, with `head` or `pushed` equal to its tip.
  A `failed` or `needs-migration` record is not one.
- A pull request left alone is recorded `unchanged`, with a reason naming
  the day it was read and what that run decided, and no `head`.
- `-f` and `-m` read every pull request they select, whatever came before.

An `update` that writes holds a lock per feedstock, from reading its pull
request to its last write (v1 §9.1, §16). A run that finds the lock held
waits for it and says so on stderr. Dry runs, `audit`, `scan`, `status`
and `apply` take none.

Added: `apply [CHECKOUT] [--dry-run]`, which makes `update`'s commits in a
local checkout, for a feedstock with no bot pull request to carry them
(§16).

- The subject is the checkout's `HEAD`. The feedstock's own files and
  history are read from the working tree, and every other read goes to
  GitHub as anywhere else, the previous version's recipe (§6.4) included.
  A tree with uncommitted changes is refused, and so is one whose remotes
  name no feedstock or more than one.
- It converts a v0 recipe before planning, as `audit` does, and compares
  with the previous version, as `update` does. It commits
  `update`'s commits, in `update`'s order, to the branch checked out. It
  pushes, labels, comments and rerenders nothing.
- What `update` would not write, `apply` does not commit: nothing on
  `trust: never`, and no dependency edit held by a withholding finding
  (§9.7) unless a conversion carries it.
- A change committed with nothing found is `committed`. One with findings,
  or a conversion swage found wrong, is `needs-review`, with the commits as
  a note.
- `audit` and the docs never offer `apply` as the way to clear `NEEDS
  MIGRATION`. A conversion with no version update is for a feedstock a
  person chose (v1 §7).

Added: `--allow-stale-names` on every command that resolves names (§8).
A failed download of `channeldata.json` or the grayskull mapping stops the
run, because a table that cannot be downloaded has usually moved. With the
flag, the last copy saved is used whatever its age, and stderr names the
download that failed and the date of the copy (§16).

### 12.2 One pipeline

`scan`, `update`, `status`, `audit` and `apply` are one function with two
switches: whether to write, and whether the subject is a pull request, a
feedstock or a checkout.

```
select    -> which feedstocks (names, family, all, or the runs in a window)
locate    -> the pull request to act on (scan/update/status) or the default branch (audit)
read      -> recipe, .ci_support, config, previous version
declare   -> Declaration, current and previous
plan      -> Plan
decide    -> Decision
act       -> push, label, comment  (update), or commit (apply); the others record what would happen
record    -> Record
```

`cli/pipeline.py` is the function; `consider` runs it from `read` on for a
`Subject`, which is a pull request's head, a default branch or a checkout
(§12.1). `status`
re-plans an open pull request rather than remembering it (v1 §8). `audit`
plans against the default branch and, for a v0 feedstock, against the
conversion swage would make (v1 §8.2). `audit` writes nothing and is the
only command given a replaying recorder.

### 12.3 Startup and completion

The CLI imports in under 100 ms: `argparse` and nothing else until a command
runs, with pydantic, ruamel and the readers imported inside the command
functions. The shell calls swage back on every TAB through `argcomplete`:
`completion bash` and `completion zsh` print its hook, the code
`register-python-argcomplete swage` would, and a completer reads the cached
feedstock and family names v1's `remember`/`recall` keep. The hook is printed
without readline's fallback, so a value swage cannot enumerate, such as
`--since 7d`, completes to nothing rather than to filenames. v1's 600-line
bash and zsh generator goes. `argcomplete` is a dependency, landing
in the same commit as the completer that first imports it, and is imported
only when the shell is asking or the hook is being printed.

---

## 13. `migrate` — frozen

v0→v1 conversion through conda-recipe-manager, with swage proofreading the
result (v1 §7, §7.0.1, §7.1). 65 feedstocks are still v0, a conversion only
rides along with a version bump, and the module has no future once the fleet
is v1. It carries over as-is, tests included, and is the first thing v2
deletes when `needs-migration` reaches zero. It is not rewritten or
simplified. It is fixed where a conversion it accepts would not render or
build (§16).

---

## 14. Verification: the rewrite is a measurement

v1's tests caught almost none of v1's real defects; the fleet did, within
minutes, every time (`CLAUDE.md`, "Verify against the fleet"). v2 is built
against the fleet from the first commit.

### 14.1 The reference

Before the first v2 commit, on `main` at `1.0.0`:

1. `scripts/reference.sh snapshot ~/code/swage-reference/1.0.0` copies
   every cache a plan reads from — the recorded GitHub reads, the
   archives, the name index, the dynamic-metadata builds — and the copy is
   never overwritten.
2. `scripts/reference.sh replay ~/code/swage-reference/1.0.0`, run from the
   1.0.0 tree, writes the reference `run.json` and rendered recipes into
   the snapshot's `runs/`. That run is what every v2 replay is compared
   against.
3. `scripts/compare_published.py` over the corpus feedstocks, its output
   kept beside them.

The snapshot rather than a live sweep, because a live sweep is one input
among four: the name index has a 24 h TTL and is rewritten in place, and
an archive or a dynamic build fetched during a replay is a read the
reference never saw.

### 14.2 The measure

At every v2 commit, `scripts/reference.sh replay` against the reference must
render every recipe byte-identically and land every feedstock in the same
outcome under §11.2's mapping; `scripts/compare_replay.py` names every
difference. A difference is one of three things, and the commit that
introduces it says which:

- a v2 defect, fixed before the commit lands;
- a v1 defect v2 chooses to fix, recorded in §16 with the feedstock
  named, with the reference's expectation for that feedstock amended in the
  same commit;
- a wording change v2 chooses — the collapse note, a finding's sentence —
  likewise recorded, and made fleet-wide in one commit.

A commit that cannot attribute a difference does not land.

> **Why** §10 freezes the read surface: change the argv and the reference
> cannot answer.

### 14.3 Tests

Fewer than v1's 1,408, and different in kind:

- **Corpus tests** carry over whole. `tests/corpus/` and the golden triples
  test behavior rather than internals.
- **Property tests** for §9.3: generated declarations over generated
  universes, checking the fidelity property, idempotence (planning the
  rendered recipe renders the same bytes), and the ordering invariants.
- **Writer invariant**: every byte outside an owned region unchanged, over
  the corpus.
- **Wording budgets** (§3.3), over the corpus and the recorded runs.
- **Reader tests** carry over per reader.
- **Unit tests of internals** — `_existing_conditional`,
  `_with_expansion_markers`, `_from_split` — do not carry over, because the
  internals do not. Their fixtures are mined for corpus cases where they
  encode a real feedstock's shape, which most do.

`pixi run check` stays the gate on every commit, and its exit status is what
is checked, never its text.

---

## 15. The order of work

One branch per step, each a pull request against `main`, each green, each
measured by §14.2. Steps 1–3 carry the risk and the payoff and go first;
nothing after them changes a rendered byte.

1. **Freeze.** Tag `1.0.0` with the entry-points branch in. Record the
   reference. Move v1's `DESIGN.md` to `docs/design-v1.md`; this file
   becomes `DESIGN.md`; extract `docs/conda-forge.md`. Copy Polaris's
   writing skills into `.claude/skills/` and point `CLAUDE.md` at them. No
   code.
2. **The grid.** `plan/grid.py` implements §9.2–9.3 and replaces
   `reconcile`, `split_by_environment` and `split_by_platform` in one
   commit; `plan/specifiers.py` holds the specifier arithmetic they shared.
   The collapse note, the selector table and the condition spellings are
   copied, not rewritten. `plan_section` builds the `Universe` from the
   parameters it already takes. Measured: byte-identical.
3. **The `Output` value.** `plan/output.py` derives §9.1, and `plan_section`
   takes one `Output` in place of the ten parameters that describe it.
   Measured: byte-identical.
4. **Findings and the decision.** `plan/findings.py` replaces `gates.py`;
   §9.8's `Decision` replaces the verdict logic in `consider` and `update`.
   Measured: same outcomes under §11.2.
5. **The record.** `run/record.py`; one constructor; renderers read it.
   `schema: 5`, with the v1 mapping. `explain` and `trust` run over the 580
   recorded v1 runs and must not fail on any.
6. **The pipeline.** §12.2 replaces `consider.py`, `audit.py`'s planning
   half, and `status.py`'s re-plan.
7. **Wording.** The comment trailer, the budgets and their test (§3).
8. **Config policies.** §5.3, in two commits: the 22-file config edit, then
   the loader.
9. **Startup and completion.** §12.3.
10. **Shims.** `--execute`, the renamed outcome, and docstrings that
    restate the design (§3.1, last rule).

Steps 2 and 4 are one branch each and are not split further: a
half-migrated plan layer has two answers to every question and cannot be
measured. Step 3 is its own branch because it changes twenty call sites in
the tests and no rendered byte.

---

## 16. Decisions

Rejected alternatives and decisions forced during v2, one paragraph each,
cited from where they apply. Each names the feedstock or sweep that forced
it and the commit that carried it.

- **`proposed` merged into `needs-review`** (§9.8, §11.2). The two buckets
  were "pushed, approve the diff" and "pushed, answer a question", and a
  maintainer does the same thing with both: looks. The `reason` column keeps
  the distinction where it is read.
- **A comment trailer instead of a link on first mention** (§3.1). Polaris's
  convention, adopted so that everything posted under the maintainer's
  account by a tool says so in the same place every time.
- **Reachability before refusal, on every model** (§9.2 step 4). v1's
  noarch path refused a platform marker before asking whether the
  declaration reached any python; its arch path asked first, for `pyodps`.
  The grid drops an unreachable declaration first on every model. No
  feedstock in the 1.0.0 reference distinguishes the two. Commit
  "Reconcile upstream's markers over one grid".
- **`built_everywhere` erases both axes on every model** (§9.2 step 2).
  v1's per-platform path erased only the machine axis and kept a platform
  comparison as a real distinction. The key says both are about upstream's
  wheel matrix, and the grid takes both as true wherever it is asked. The
  three entries in `config/` are on `ONE` and `PER_CELL` outputs, where v1
  already erased both. Same commit.
- **The widest declaration is chosen over the whole universe** (§9.3
  step 7). v1 grouped declarations by where they held within one artifact
  on the per-platform path and over the whole grid elsewhere. Per artifact,
  two declarations gated on different pythons but both reaching one cell
  would have been read as alternatives and stopped for having no widest;
  over the universe they are the conjuncts they are. Same commit.
- **`overruled_constraints` settles nothing on a per-cell artifact** (§9.3
  step 7), as in v1. A contradiction on one build is upstream contradicting
  itself about that build, which no bound in config can decide; the entry
  is for one artifact serving a range.
- **The rung is a parameter of the decision, and the comment still names
  it** (§9.7, §9.8, §11.3). v1 listed the rung as a check, G6, and its
  sentence as one bullet among the findings; on a `propose` push with nothing
  found that bullet was the whole list. §11.3's comment is `said` halves
  only, which on such a push is an empty list under "because:". So the rung's
  sentence stayed a bullet, in the position G6's had, until step 7 settled
  the comment's shape. Commit "Rename the outcomes to §11.2's thirteen".
- **The rung is a sentence of the comment's body, and a conversion's comment
  omits it** (§3.2, §11.3). The list is what was found, and the rung is not a
  finding; a conversion is never labeled whatever the rung, so naming it
  there answers nothing. The body fits §3.2's 55 words with the list and the
  trailer excluded, and a conversion's rerender request counts as body.
  Commit "Say the rung in the comment's body and sign the comment".
- **The terminal line is the check's sentence and the first finding's
  subject** (§3.2, §11.3). v1 printed the first finding's whole sentence, up
  to 320 characters, and counted the rest of that check's findings; the line
  now reads ``a requirement is not accounted for: `six >=1.11.0` (+2 more
  findings)``, counting every other finding, and `explain` holds the
  sentences. A stop's first line is the line, without the feedstock's name
  where the message opens with it, and a config paragraph -- `unmaintained`,
  a `manual` or `none` upstream's `reason` -- is the stop rather than the
  line, so `explain` prints it under STOPPED and then the verdict. Six
  checks' sentences were shortened to fit, and `cross-build-copy`'s subject
  is the output rather than the section phrase. Every `needs-review`,
  `not-read` and `skipped` feedstock in the reference moves. Commit "Print
  twelve words beside a feedstock".
- **The `Plan` carries its recipe and its release, and no `rechecks`**
  (§9.8). `unchanged` is a comparison with the recipe's text, the record
  quotes the recipe's lines beside the plan's, and the release's name is
  what the commit message and the comment say; v1 threaded the two beside
  the plan through `PlannedRecipe` into every consumer. The `recheck`
  findings are what the design's `rechecks` field would have held, read off
  the sections' overrides. Commit "Produce §9.8's Plan, findings and
  rendering included".
- **The decision takes "no pull request" as a parameter** (§9.8). `audit`
  bucketed with a `readiness()` of its own and asked `decide` only for the
  action; the two differed in one fact, that nothing waits on CI where
  there is no pull request, and in a floor at `needs-migration` applied
  by hand. One function with the fact as a parameter is what §12.2's one
  pipeline can call. Commit "Decide an audited feedstock through decide()".
- **`record()` takes the outcome, not only a decision** (§11.1). The
  five-argument form assumed every record follows a decision; 64 of the
  reference sweep's 488 records are stops with no plan behind them, and a
  `Decision` for a stop would carry a sentence the record derives from the
  stop itself. The plan carries what four of the old keywords did. Commit
  "Run scan, update, status and audit through one pipeline".
- **No `exclude` key, and no `excluded` on the `Output`** (§5.1, §9.1). v1
  §3.3.13 designed `outputs[].run.exclude` and it was never implemented. The
  omissions it was written for are `skip` entries on `airflow`, with the
  reason as a comment, and a dependency conda-forge lacks is `not_packaged`.
  A field with no key to fill it would be read by nothing. Commit "Plan each
  section from one Output value".
- **Four checks said their remedy inside `said`** (§3.1, §9.7).
  `unclassified-extra`, `orphaned-output`, `computed-dependencies` and the
  dropped-extra case of `unresolved-name` named `supported`, `skip`,
  `extras_as_outputs.supported`, `dynamic_dependencies: trust`, `name_map` and
  `embedded_extras` in the half a comment publishes, as v1 did. Each is now
  the finding's `remedy`, and `said` says what is wrong in the recipe's and
  upstream's terms. Every feedstock those checks hold moves in the reference,
  `azure-synapse-artifacts`, `snakebite-py3` and `morefs` among them. Commit
  "Keep the remedy out of the half a comment publishes". `test-matrix` named
  `test_matrix` the same way, and moved when the budget test found its
  sentence at 36 words; commit "Measure every surface against §3.2".
- **`source_versions: never` is `review`, not a third value** (§5.3). The
  section's first draft said absence means off, which left `review` with no
  behavior of its own: swage under `never` already reports the conflict and
  holds for a person, which is what `review` means everywhere else, and §1
  allows the edit under `auto` alone. So the default is `review`, the old
  spelling reads as it, and no `source-version` finding is added for a
  rung no feedstock is on. Commit "Spell every proving-period policy
  review or auto".
- **A pull request needing no change is labeled on `trust: auto`** (§1,
  §9.8, §11.2). v1 §5.2 ruled the label out on that path, and the reason it
  gave was that the path pushes nothing. `yandexcloud` reached it on
  2026-09-23 and showed the rule up: the rung had never been read in the
  `unchanged` branch, so a blessed feedstock and a `never` one were told
  the same thing. Labeling there merges what the checks passed on, inside
  the window v1 §5.2 identifies and leaves open. The bucket is `labeled`
  rather than `automerge` so that `swage status` keeps `automerge` for a
  pull request that gained a commit since swage pushed to it, which is the
  one thing its line says. Commit "Label an unchanged pull request while
  its CI runs".
- **A finding is published on a pull request needing no change** (§3.1,
  §9.8). The four comments added with this rule covered a recipe that
  already matched and nothing outstanding; a recipe that already matched
  and *something* outstanding stayed silent, which is the pull request with
  the most to say. `apache-airflow-providers-amazon` #98 is the case: the
  bot bumped 9.23.0 to 9.36.0, every requirement already matched, and three
  temporary entries had not been re-checked at the new release. Left
  silent, the maintainer merging it cannot see that the recipe deviates
  from upstream in three deliberate places. The sentence about CI was
  dropped from the draft of this comment: `merge_check` is None wherever a
  finding holds, so swage does not know. Commit "Publish what a matching
  recipe is still held by".
- **An extra transcribed into `run_constrained` is reported, not classified**
  (§9.7, §9.8). G9 withheld the push until every entry was associated with
  an upstream extra, which asked "which extra is this?" when the question
  worth asking is why an extra's bound applies to environments that never
  requested it. `litellm` forced it: its `google` extra transcribed as
  `google-cloud-aiplatform ==1.133.0` made the package uninstallable
  alongside `apache-airflow-providers-google`, and upstream relaxed the
  bound one release later. swage detects the transcription itself by
  reading upstream's extras, so the config key stopped being the evidence
  and became the decision. The check is gone; ten entries across
  `dnspython`, `pyjwt` and `grpc-interceptor` are reported, and the four
  deliberate bounds on `gdal`, `proj.4` and `google-re2` are silent. Commit
  "Report a run constraint transcribed from an upstream extra".
- **The rung is published as behavior, not as a key** (§3.1). The comment
  said "`trust` is `propose` for this feedstock, which leaves the label to a
  person", and `CLAUDE.md` offered that as the example of a sentence a
  maintainer can act on, "because it names a real key in a real file they
  can go and edit". The file is in this repository, which the reader of a
  conda-forge pull request cannot edit and has never seen, so the premise
  held for the maintainer running swage and not for the audience the test is
  about. "swage does not have permission to add automerge" was considered
  and is worse: it names a mechanism the reader does recognize, GitHub's,
  and sends them looking for a problem that is not there. The sentence is
  now "swage is set to leave the label to a person on this feedstock", and
  §3.1's rule holds without an exception. Commit "Say what the rung does
  rather than what it is called".
- **A pull request that needed no change is commented on** (§3.1, §9.8).
  v1 commented only where something was outstanding, which left the check
  unrecorded on exactly the pull requests where no commit records it: 60 of
  the 119 distinct pull requests in the six weeks to 2026-09-23. A
  maintainer approving one of those had nothing to point at for what had
  been checked, and a co-maintainer had no way to know it happened -- 73 of
  the 99 v1 feedstocks readable locally have more than one maintainer. The
  same gap covered a pushed-and-armed pull request, whose label was the only
  trace that swage rather than a person armed it. Commit "Say on the pull
  request that swage checked it".
- **`is_known` is not a shim** (§2.2, §11.1, §15 step 10). §2.2 listed it
  among the shims to drop, and §15 scheduled that for the last step. It is
  the test behind §11.1's rule that an outcome this swage has no row for is
  kept, printed in a bucket of its own and counts as needing a person,
  which v1 §9 argues and the 580 recorded runs exercised when
  `nothing-to-reconcile` became `not-reconciled`. Dropping the function
  would drop the rule, so both lists name only `--execute` and the renamed
  outcome. Commit "Say which shims step 10 drops".
- **An exclusion outside the collapsed range is dropped** (§9.3 step 8,
  §9.6). v1 rendered every `!=` the intersection held, wherever the bounds
  had ended up. `pymilvus` excludes eight grpcio releases below python 3.14
  and asks for `>=1.75.1` above it, so the collapse wrote a floor above all
  eight and then refused them one at a time -- a line that rules nothing out
  and reads as distrust of releases it cannot install anyway. A dropped
  exclusion is also one the note no longer names. Commit "Drop exclusions
  that the bounds already rule out".
- **The admin service's pull requests can be pushed to** (§10). v1 §3.4.1
  recorded that `conda-forge-admin` forks with `maintainer_can_modify`
  false, so swage could read and plan its bumps but never write to them,
  and left "a bump swage cannot write to deserves its own verdict" as open
  work. The flag describes the pull request, not the fork: it reads false
  on every merged one whoever filed it -- the autotick bot's included,
  which swage pushes to routinely -- and true on every open one, including
  all forty of the admin service's sampled across conda-forge on
  2026-09-23. Reading it after a merge is where the claim came from.
  swage has pushed to an admin bump and did not notice: `isschecker` #5
  carries "Reconcile recipe dependencies with upstream metadata", and no
  push refusal appears among 4,270 recorded failures. No code acted on the
  claim -- one push path already serves both accounts -- so the verdict it
  called for is not work that needs doing. Commit "Drop the claim that
  admin bumps cannot be pushed to".
- **`update` has `--all`** (§12.1). v1 §8 left it off the command that
  writes and made naming the volume control. By 2026-09-25 the morning run
  was `update -f` over every bot pull request filed overnight, 8 to 15
  names gathered by hand, 135 pull requests in 21 days. The bot's filing
  rate bounds the volume either way, and `trust` bounds each write. A plain
  sweep would re-read the pull requests still open from earlier days, 27
  that morning, and re-reading writes: the no-change comment's closing
  sentence follows CI, so one read again after CI finished gets a second
  comment, and one swage pushed to gets "Nothing to change" under its own
  commit. A date filter was rejected: it re-reads a pull request already
  handled that day and skips one somebody has pushed to since. The commit
  is the key. v1 runs do not count, because a v1 `update` without
  `--execute` wrote nothing and its record cannot say so. Running it on a
  timer, to reach pull requests while CI still runs, was considered and
  dropped: conda-forge's CI on these finishes in a minute or two. Commit
  "Add update --all for the pull requests nothing has read".
- **UNCHANGED names only what a person acts on** (§3.2). swage said "none
  a version update" beside every feedstock whose open bot pull requests
  were all migrations, adding "the bot files no more" at four, and "no
  feedstock repository" beside `all-members`. Over the fleet `update --all`
  made those the only lines under UNCHANGED, and none asks anything of the
  reader. The four was wrong besides: the autotick bot stops filing once
  four of its own version updates sit unmerged (docs/conda-forge.md), and
  its rebuilds never count. `audit`'s backlog note now counts only those,
  read from the bot's branch naming (`6.1.123_hfd2283` against
  `rebuild-python315-0-1_h7476d9`) because a v0 feedstock's backlog counts
  as much as a v1 one's. If the bot renames its branches the note goes
  quiet; it is advice, and nothing is decided on it. Commit "Say nothing
  of pull requests nobody has to act on".
- **A v0 feedstock's migration is left alone, and its version update is
  named** (§3.2, v1 §7). swage routed a v0 recipe to NEEDS MIGRATION before
  asking whether the pull request moved a version, so `python-igraph` #101,
  a rebuild for python 3.15, was reported as waiting on `--migrate`, and
  `--migrate` would have converted it there. A conversion rides along with
  a version update and nothing else. The version is read from the line of
  `meta.yaml` that states it, `{% set version = ... %}` or `version:` under
  `package:`, which covers 340 of the 347 recipes checked out locally and
  every feedstock among them. Where either side cannot be read, the pull
  request is still reported. The record now carries a reason, "version
  update to 1.9.0", and the pull request's address, because on `update
  --all` the bucket was otherwise a count with nothing under it. Commit
  "Name a v0 version update and leave a v0 migration alone".
- **Own extras are expanded by the planner, not the reader** (§9.5, v1
  §3.3.12). The rule was specified in v1 and never built;
  `google-cloud-bigquery` skipped its `all`, so nothing needed it until
  `sqlalchemy` 2.1 put `sqlalchemy[asyncio]` inside five of its extras and
  made each legacy spelling name the extra it aliases. Expanding in the reader was tried first and
  replaced `wetterdienst-with-mcp`'s dependency on `wetterdienst-with-restapi`
  with fastapi, httpx and uvicorn, overriding a `name_map` entry the reader
  never sees. Commit "Expand an extra that names the project's own".
- **A missing repository is quiet only for a discovered name** (§12.1, v1
  §3.4). v1 let the read deal with `all-members`, a team with no repository,
  by recording it `unchanged` with no reason. The same branch caught names
  typed with `-f`, so `update -f microsoft-kiota-serialization-`, a name
  completed one word short, reported "no open bot PR": a typo presented as a
  feedstock that was read and found fine. A typed name that 404s is now
  `failed`. Checking names while selecting them was not an option, since a
  named feedstock deliberately costs no call before its own reads. Commit
  "Report a named feedstock that does not exist".
- **`conda-forge.yml`'s `bot.inspection` is swage's to write, where config
  says so** (§1, §5.3, §9.8). 253 of the 490 feedstocks had
  `update-grayskull`, under which the bot rewrites the requirement lines swage
  reconciles: on `apache-airflow-providers-http` #59 it turned `asgiref
  >=3.11.1` back into `>=2.3.0`, dropping a floor upstream sets for newer
  Pythons, and a merge on green before swage reached the pull request would
  have shipped it. Still, on a feedstock whose other maintainers merge on
  green without swage, grayskull's edits are better than none, so the switch
  is named per feedstock rather than made fleet-wide; the first batch is the
  feedstocks with one maintainer. Deriving that from `recipe-maintainers` was
  considered and not done: which feedstocks switch is a judgment, and config
  is where swage's judgments are recorded, with their reasons. The switch is
  its own commit so the reason travels with the line, and it rides on a
  pull request swage already pushes to rather than one of its own. Commit
  "Switch a named feedstock's bot to hint-grayskull".
- **Only the newest run of a GitHub Actions workflow counts** (§10). A
  commit can carry two suites of one workflow: on `isschecker` #7 two
  `pull_request` events a second apart started the build twice, and
  conda-smithy's `cancel-in-progress` cancelled the first. Combining every
  suite as "a failure anywhere" reported a passing pull request as `CI
  failed: github-actions`. conda-forge keys suites by app and lets the one
  GitHub lists last win, which got this case right by order alone. Where a
  commit has more than one Actions suite, swage now reads its workflow runs
  and drops each suite a later run of the same workflow replaced, the same
  rule as a re-posted status; a failure in any workflow's newest run still
  refuses. Commit "Count only the newest run of each Actions workflow".
- **A conversion on the branch leaves a version update a version update**
  (§10, v1 §3.4.1, §7). The version a pull request bumps from was read only
  from the base's `recipe.yaml`, so once a conversion rode along on the
  branch the base had none, and the bump read as a migration. `aiohttp`
  #145, converted by hand after swage refused it, was then reported "no
  open bot PR". Where the base has no `recipe.yaml`, its version is now read
  from `meta.yaml`, the same line `v0_versions` reads. Commit "Read a v0
  base's version under a converted branch".
- **A removed line is not also unaccounted** (§9.5, §9.7). Every line
  without provenance was reported to G1, dropped or not, on the reasoning
  that going is not the same as being explained. On `wetterdienst` 0.140.0,
  which dropped `cloup`, that produced G1's "in no upstream version" beside
  G8's "gone in 0.140.0": the first is false, its remedy points at
  `add_requirements` for a dependency upstream retired, and it would hold
  the line under `removals: auto`, which §9.5 says acts on it. G8 already
  holds the removal under `review`, so G1 now reports only what the recipe
  keeps. Commit "Leave a removed line to the removal check".
- **A converted recipe's string methods become filters** (§13, v1 §7.1).
  v1 §8.2 says `name.replace('-', '_')` works in v1's minijinja. It does
  not: rattler-build has no methods on a string, and the conversion pushed
  to `azure-servicebus` #26 failed its rerender on that source URL. swage's
  reader had been taught the method form on the same belief, so reading the
  conversion back passed. The converter now respells `replace`, `lower` and
  `upper` as the filters of the same name and reports the correction; the
  render below refuses any other method. Ten v0 recipes are affected.
  Commit "Respell a converted recipe's string methods as filters".
- **A conversion is rendered by rattler-build before it is pushed** (§13,
  v1 §7.1). Reading a conversion back proves swage can plan against it, not
  that conda-smithy can rerender it. Of the fleet's 111 v0 feedstocks, CRM
  converts 105, and on `main` 26 of those would not render. The converter
  now corrects six defects: string methods (above), `max_pin` where
  rattler-build reads `upper_bound`, a test entry holding only the python
  floor, a quoted line with two templates that CRM garbles, a `.*` CRM puts
  on a build string instead of the version, and a top-level `requirements:`
  beside `outputs:`, which v1 takes only per output. 99 then render.
  `plan_migration` runs `rattler-build build --render-only` for each
  operating system the feedstock builds on, against that platform's own
  `.ci_support` file, and refuses a conversion that fails. The 6 it
  refuses need a person: a license that is not SPDX (`jigsaw`, `jigsawpy`,
  `output_viewer`), a `{% set %}` expression CRM writes as a string
  (`zoltan`, `r-proj4`), and `markupsafe`, refused already. A
  rerender also renders the platforms a recipe skips, against the global
  pinning, which rattler-build cannot read without conda-smithy; a
  conversion broken only there still reaches the pull request.
  rattler-build becomes a dependency. Commits "Rename a converted pin
  call's max_pin to upper_bound" through "Drop a multi-output recipe's
  top-level requirements".
- **A capped `python` still gains the latest test** (§9.6, v1 §3.7).
  conda-smithy skips the check when `run` has `python` with a `<`, and
  swage ported that, so `openlineage-python`'s `<4.0` left its test on the
  minimum, as did every recipe capped at 3.14 or 3.15. `"*"` is solved
  against `run`, so under a cap it tests the newest Python below it, which
  is what the entry is for. v1 read a latest test under a cap as demanding
  a Python the recipe excludes; it never does. Commit "Complete the test
  matrix under a python cap".
- **The upstream floor is compared per minor** (v1 §4.1, §9.2).
  `gcloud-aio-bigquery` declares `>=3.11.3` against a `python_min` of 3.11,
  and v1's comparison read 3.11 as 3.11.0 and stopped, telling the
  maintainer to set a `context.python_min` that can only name a minor:
  3.11.3 breaks the `host` pin and 3.12 drops a Python upstream supports.
  The floor counts as supported when upstream supports its last patch, as
  the grid evaluates a marker. Commit "Compare the upstream python floor
  per minor".
- **A floor upstream raises is raised in the recipe** (§1, v1 §4.1). v1
  stopped there, calling the raise a packaging decision. It is upstream's:
  a noarch package claiming a Python its upstream refuses does not install
  there, so the stop only held back a fix with one possible answer. swage
  sets `context.python_min` to the oldest minor upstream allows, the
  highest across noarch outputs, adding the entry after the last context
  entry where `.ci_support` supplied the floor. The universe starts at the
  raised floor. It stays routine, with a note. Upstream supporting nothing
  from the floor up is still a stop. Commit "Raise python_min to the floor
  upstream states".
- **An entry conda-forge's floor covers is removed** (§1, §9.5). The entry
  is needed only where upstream asks for more than conda-forge's floor,
  which is what `.ci_support` says: conda-smithy renders it from the global
  pinning, not the recipe. When conda-forge moved to 3.11 in September
  2026, `openlineage-python`'s 3.10 fell below it, and `e3sm_diags`, `zppy`
  and `e3sm_to_cmip`'s 3.11 become redundant at their next rerender. An
  entry at or below conda-forge's floor is removed, and `removals: review`
  asks first, through a check of its own whose summary line says what goes
  and why: G8's "a requirement would be removed" was wrong about what it
  is. One above both floors is a
  maintainer's and kept. Commit "Remove a python_min conda-forge's floor
  covers".
- **A version-independent output is its own build model** (§1, §9.1, §9.3).
  `build.python.version_independent: true` builds one package per target,
  against `python_min`, installed on every Python from there up: the `abi3`
  shape. swage had no row for it and read it as architecture-specific, so
  `pinecone`'s test stayed on the minimum while the linter asked for the
  latest, and a `python_version` marker would have become a
  `match(python, …)` condition evaluated at `python_min` alone. It is
  `PER_TARGET`: Python collapses inside each artifact, as for noarch, and
  platform and machine translate between them, as for arch. It takes a
  floor, the floor raise and removal, and the test matrix. `pinecone` and
  `cf_units` set it. Commit "Model a version-independent output as one
  package per target".
- **An output that chooses whether it is version-independent is refused**
  (§1, v1 §3.3.5). conda-forge's abi3 migration writes
  `version_independent: ${{ is_abi3 }}`, so one output builds an abi3
  package for every Python from the floor and one free-threaded package per
  Python, from one requirements list. That is `use_noarch`'s shape, and a
  python marker has no single correct reading across the two. `netcdf4`
  sets it; it was `needs-review` before and is refused now. Commit "Refuse
  an output that chooses whether it is version-independent".
- **An arch output's floor is raised in `build.skip`** (§1). The raise
  above read noarch outputs only, so `timezonefinder` 9.1.0's
  `>=3.12` reached a recipe skipping `<3.11` and its 3.11 builds failed
  with nothing said. An arch output has no `python_min`; its floor is the
  `match(python, …)` condition that keeps conda-smithy from rendering the
  variant. Where `.ci_support` builds a Python upstream excludes, swage
  raises that condition to the oldest minor upstream allows, keeping its
  quotes and operator, and the output's universe starts there. A
  version-independent output takes `python_min` instead. Only a
  whole condition or an alternative of a top-level `or` is raised: there,
  skipping more skips nothing else. With no such condition the output is
  held by G17, since where a new condition goes is the recipe's to say. A
  condition already at upstream's floor is a recipe a rerender has not
  caught up with, and needs neither. Commit "Raise an arch output's python
  floor in build.skip".
- **A raised `build.skip` is rerendered, not labeled** (§9.8,
  `docs/conda-forge.md`). `.ci_support` still builds the Python the skip
  now leaves out until conda-smithy renders it again, and the rerender is a
  commit after swage's, which strips a label placed before it. On `trust:
  auto` the push goes unlabeled, in the new `rerendering` bucket, and its
  comment ends with conda-forge's rerender request. The next update reads
  the rerendered head as a pull request needing no change: `labeled` while
  CI runs, `ready-to-merge` after. Below `auto`, or under a finding, the refusal comment
  carries the request instead. Commit "Ask for a rerender after raising
  build.skip".
- **`apply` commits to a checkout** (§12.1). On 2026-10-25,
  `azure-storage-file-share` needed a v0 conversion and a dependency fix
  for a release it already built, with no bot pull request open. `update
  --migrate` acts only on a bot pull request and pushes only to its branch.
  The workaround was an audit, a script calling `plan_migration` and the
  message builders, and the commits made by hand. `apply` on the same
  commit makes the same two commits, byte for byte. It is a command rather
  than an `update` flag because none of `update`'s labels, comments or CI
  readings apply. It refuses what `update` refuses, because those refusals
  are about the recipe left behind rather than about publishing it.
  Bumping `build.number` and adding a maintainer were left out: each is a
  one-line edit a person decides on. Commit "Add swage apply, which
  commits to a local checkout".
- **The lock is per feedstock, and a held one is waited for** (§12.1). v1
  §9.1 promised a lockfile, and none existed until two sessions on one
  machine became ordinary. A double push was already impossible: swage
  never forces, and a clone whose head moved since planning stops. What
  two runs could still do was both post a comment the other had not yet
  left, and interleave a re-arm's unlabel and label. Per feedstock rather
  than per run, so two updates over different families do not serialize.
  Waiting rather than failing, because the other run finishes a feedstock
  in seconds and a `failed` record would be a person's to clear. The lock
  is the operating system's (`flock`, or `msvcrt.locking` on Windows), so
  a crashed run leaves none behind. Commit "Hold a lock per feedstock
  while update writes to it".
- **A name table that cannot be downloaded stops the run** (§12.1). On
  2026-10-29 `regro/cf-graph-countyfair` began answering 404, and every command
  that resolves names failed once its one-day cache expired. Falling back
  to the stale copy by default would have kept swage running on a table
  nobody updates any more, with nothing to say it had moved. The failure
  is what found the move, so it stays the default, and
  `--allow-stale-names` covers the hours until the URL is fixed. Commit
  "Allow a stale name table when asked to".
- **Discovery reads repositories, not teams** (§10, v1 §3.4). A recipe
  that lists `conda-forge/openlineage-python` grants that team the
  repository without adding its members to the feedstock's own team, so
  `user/teams` missed `openlineage-dbt`, `openlineage-airflow` and
  `openlineage-integration-common`. Listing the repositories org membership
  reaches found those three and lost none of the feedstock teams. It does
  not filter on push access: discovery says what a person maintains, and a
  push that is refused says so when it happens. `shapely`, recreated after
  an accidental deletion, is the one feedstock whose own team has read
  access only. Commit "Discover feedstocks through every team that reaches
  them".
- **A conversion renames `bld.bat` to `build.bat`** (§13, v1 §7.1).
  conda-build runs `bld.bat` on Windows and rattler-build runs
  `build.bat`, and CRM converts only the recipe. `pyamg-feedstock` #49
  was converted with its `bld.bat` left behind. Of 15 v0 feedstocks
  with one, nearly all compiled (`curl`, `hdf5`, `lapack`, `poppler`),
  the script is their whole Windows build, and the render cannot catch
  it because `--render-only` never looks for a script. The conversion
  commit now carries a `git mv`, which keeps the script's bytes and
  shows as a rename. Commit "Rename bld.bat to build.bat when converting
  a recipe".
- **A conversion runs the `run_test.*` scripts conda-build ran unasked**
  (§13, v1 §7.1). conda-build runs `run_test.py`, `.sh` and `.bat` when they
  sit beside a single-output recipe; rattler-build runs nothing it is not
  told to. `pyamg-feedstock` #49 was converted with its test suite in a
  `run_test.py` nothing ran, and nine v1 feedstocks converted by hand
  before swage carry one too. swage writes each into the v0 `test:` section
  before CRM converts it -- the file, the command, and `python` for a `.py`
  -- so it lands in the same script test as the `requires:` and `files:` it
  ran with: igraph's `run_test.sh` compiles a file `files:` ships. The
  ledger still counts only the conditions the recipe stated. A recipe with
  `outputs:` is left alone, as conda-build leaves it. Commit "Run a v0
  recipe's run_test scripts after converting it".
- **A folded conditional is split, not replaced whole** (§9.4). The bot's
  version updates fold adjacent entries with the same condition into one
  `then:` list. 35 of the fleet's 376 v1 recipes held such an entry in a
  requirements section on 2026-11-03. Where swage planned any line inside
  one, it replaced the whole entry, and a line it did not derive went with
  it, unreported. Splitting keeps that line under its condition, where it is
  attributed like any other. An `else:` or a nested condition has no
  remainder to keep, so the feedstock is refused. Commit "Keep the rest of
  a conditional when swage replaces part of it".
- **Adjacent conditions are folded as the bot folds them** (§9.6). The
  bot's version updates run cf-scripts' `CombineV1ConditionsMigrator` over
  every v1 recipe, which folds adjacent entries with the same condition.
  swage wrote one entry per dependency, so on any feedstock where it and
  the bot both wrote a section, each undid the other's change. Only the
  same-condition rule is ported. The migrator also folds a negated pair
  into `then:`/`else:` and nests `a and b` under `a`, but an entry with an
  `else:` or a nested condition cannot be split again (§9.4), so swage
  leaves those to the bot. Commit "Write adjacent conditionals sharing a
  condition as one".
- **`pkg-config` is renamed `pkgconf` before planning** (§9.6). conda-forge's
  linter hints that `pkg-config` is deprecated. `pkgconf`'s preferred build
  installs a `pkg-config` executable, so build scripts need no change. The
  rename precedes planning because `shapely` keeps the line in `host`, which
  the planner writes whole. A bound counts `pkg-config`'s releases, which say
  nothing about `pkgconf`'s, so a bounded line is left; on 2026-11-12 only
  gdal, at `trust: never`, had one in a v1 recipe. Unlike the test matrix,
  there is no choice in it for a policy to hold, and CI still has to pass
  before anything merges. Commit "Replace pkg-config with pkgconf".
- **A comment names a convention rather than claiming a match** (§9.8).
  Every comment on a push opened "swage updated `recipe/recipe.yaml` to
  match" the release. On `cprnc-feedstock` #3 the push was the rename
  alone, and the comment credited it to `CMakeLists.txt`, which says
  nothing about pkgconf. The armed comment names each convention, at 50
  words at most. The other two cannot: naming one put the comment leaving
  the label off at 58 to 79 words, against 55. They drop the claim instead.
  The test matrix's reason is shortened to "so it also runs on the newest
  Python" for the same budget. Commit "Say what a push changed, not that
  it matched the release".
- **A conversion folds its conditions too** (§13, §9.6). CRM writes one
  `if:` entry per selector comment, so a v0 cross-compilation block of three
  lines becomes three entries under one condition. 24 of the 143 convertible
  v0 recipes in swage's cache convert that way, `psycopg2-feedstock` #152
  among them. The conversion's requirements sections are folded as a
  planned section is, before the dependency commit, so that commit holds
  only dependency changes. The ledger then counts fewer `if:` entries than
  lines. Commit "Fold adjacent if: entries when converting a recipe".
- **An output pinning a sibling takes no core by default** (§9.1). It
  installs upstream's dependencies through the pin, so listing them again
  is redundant. On `email-validator-feedstock` #19, swage gave the
  `email_validator` alias `dnspython` and `idna`. In the cache of
  2026-11-12, all 85 configured outputs of this shape said `core: false`,
  and every unconfigured one was planned wrong: email-validator; slack-sdk,
  whose alias was given `setuptools` in `host`; connexion's four `-with-*`
  outputs; and gdal's 17 plugin outputs, given the Python bindings' build
  backend in `host`. The pinned sibling must be built from the same
  release: `psycopg` pins `psycopg-c`, a different sdist, and takes core. A
  pin under a condition does not count. Commit "Give an output pinning a
  sibling no core dependencies".
- **A declared file the release lacks is a moved declaration** (§6.2, §11.2).
  v1 §3.6.8 stopped the feedstock as `failed` when a path in
  `upstream.declares` was not in the archive. zstash 1.6.1 replaced
  `setup.py` with `pyproject.toml`, and the bump failed: a release swage
  read correctly, reported as one it could not read. The files still there
  are read, the missing ones are named in the reason and the diff, and the
  outcome is `declaration-moved` on a pull request and a default branch
  alike, so a stale pointer still needs a person. Commit "Report a missing
  declared file as a moved declaration".
- **A hand-written label is swage's only where swage writes what it says**
  (§9.4). v1 §6.1 retired `# pandas extra` and `# celery[redis]` as the
  shorthand for swage's extra header and expansion markers, matched on
  shape alone. virtualenv's `# python-sbom[hatch]` has that shape and was
  deleted on `virtualenv-feedstock` #219. The expansion's `hatchling` is
  the same line upstream declares directly, so nothing is attributed to the
  extra and no marker is written in the label's place. A label is now
  dropped only where the section carries the header it repeats. A replay
  of the fleet keeps five more, in constructive_geometries, python-hdfs and
  retryhttp, and changes nothing else. Commit "Keep a
  maintainer's extra label unless swage writes the same header".
- **An extra upstream already covers is captioned** (§9.6). Every line of
  virtualenv's `python-sbom[hatch]` expansion is one upstream declares
  directly, so the expansion plans nothing of its own and gets no markers,
  which reads as an extra nobody noticed. The dependency carrying it gets
  `# python-sbom[hatch] extra already accounted for`. Commit "Caption an
  extra whose lines upstream already declares".
- **A comment another maintainer wrote is never removed** (§9.4, §9.7,
  §10). Wording was the wrong test of ownership: `# python-sbom[hatch]`
  looked like swage's and was ocefpaf's, and a removed or merged line took
  its comments with it whoever wrote them. Another maintainer is any author
  of the line's last commit who is neither the person running swage, by
  hand, through swage or another tool, nor a conda-forge bot. `web-flow`
  counts as a bot, because swage's own `Co-Authored-By` trailer resolves to
  it, and so does `claude`, an agent's trailer. A co-author with no GitHub
  account is a tool, and an author with none is a stranger, except the
  airflow updater swage replaced, which committed as
  `airflow-providers-updater` for whoever ran it. Without those two, a
  replay of the fleet duplicated swage's headers on three feedstocks. Their comment is kept beside any header of swage's that
  repeats it, and a rendering that loses one anyway is `others-comment`,
  which withholds: the comment is probably why the line is there. Checked
  on the rendered text, by count, so every path that drops a line is
  covered. A conversion is exempt, because its recipe is always reviewed
  and stale comments are part of what it cleans up. Commit "Never remove a
  comment another maintainer wrote".
- **A `setup.cfg` is a declaration** (§6.2). v1 §3.6 declined the reader
  at one feedstock, chemdyg, and said a second would reopen it.
  weaviate-client's recipe says 4.24.0 and 4.24.1 reached PyPI as wheels
  only, so it builds from the tag tarball, whose `pyproject.toml` has
  `[build-system]` and no `[project]`; the run dependencies are in
  `setup.cfg` alone. Over the 1,343 cached archives on 2026-11-27, seven
  are newly read (two weaviate-client releases, five chemdyg), four are
  refused because `setup.py` adds to `install_requires` or
  `python_requires` (snowflake-connector-python, python-crc32c, cime), and
  no archive swage already read changes. The `setup.py` check is a text
  search rather than a parse, so a comment naming a keyword refuses too.
  Commit "Read a setup.cfg where no other file states the dependencies".
- **`"*"` is described as what the solver allows** (§9.6, §9.8). The
  comment said `"*"` meant the python test "also runs on the newest
  Python". It means the newest Python the test environment solves for, so a
  dependency not yet built for 3.15 quietly moves it back to 3.14, as
  pymilvus-feedstock #41's reviewer pointed out. Both the comment and the
  finding now say "the newest Python its dependencies allow", at 42 words
  for the longest comment against 50. Commit "Say that `"*"` tests the
  newest Python the dependencies allow".
- **A maintainer's own latest Python completes the test** (§9.6). v1
  §3.7 read conda-smithy's check as demanding the exact entry `"*"`, which
  it did until its #2653 in August 2026. It now accepts any two different
  versions that are not all the minimum. swage still demanded `"*"`, so it
  added one beside pymilvus's `${{ python_check_max }}.*`. A pinned latest
  fails when a dependency is not yet built for it, where `"*"` would test
  an older Python instead. Over the 386 recipes in swage's cache,
  pymilvus's is the only test this changes. Commit "Leave a
  maintainer's latest Python test as written".
- **A noarch package can be built once per range of pythons** (§1, §9.1,
  §9.3 step 11). v1 §3.3.3 held that `python_min` cannot differ per
  variant, but conda-forge documents giving it several values in the
  feedstock's variants file, each building one noarch package conditioned
  on `match(python_min, ...)`. apache-airflow-providers-snowflake 6.22.0
  needed it: upstream requires a connector >=5.1 on python 3.14, and below
  it requires snowpark, which caps the connector below 5. The values are
  read from `.ci_support`'s file names, as the pythons are. The
  range-dependent dependencies form one entry, as the documentation writes
  it, and not one each: written one each, the notes had no branch to sit
  above and were lost, and a reader could not see the variants side by
  side. The `python` lines are derived because the caps follow from the
  variants. `context.python_min` would override every variant, so where
  upstream raises its floor swage stops rather than write it, and leaves
  the variants file to a person. The conditions use single quotes, as the
  documentation does, so a recipe written from it is unchanged. Commit
  "Build a noarch package once per python_min range".
- **`outputs[].run.exclude` exists after all** (§5.1, §9.1, §9.5). It was
  left out above because no feedstock needed it. esmpy does: upstream lists
  setuptools-git-versioning to run, with a comment saying it should not be
  needed, the recipe patches it out, and swage added it back on
  conda-forge/esmpy-feedstock#95. It covers `run` alone, as v1 §3.3.13 drew
  it, because esmpy needs the same package in `host`. Two things differ from
  v1's design. The entry holds a `reason:` as every other such key does, and
  the reason is not rendered into the recipe, where a maintainer's own
  comment already survives. Commit "Let an output leave out a run
  dependency".
- **The recipe's order stands** (§9.6). v1 §6 put each section in one order
  for the whole fleet: `python` and `pip`, then upstream's order, then the
  rest alphabetized. Maintainers choose an order too, and a bot that undoes
  it on every update is a poor collaborator. In the live sweep of
  2026-12-09, 98 of the 437 rendered recipes had existing lines moved, 66 of
  them with more than one maintainer, and in 15 the order was the whole
  change. Replayed under this rule, only
  apache-airflow-providers-snowflake moves any, where step 11 joins several
  lines into one entry. What is given up is one order across the fleet, and
  with it a recipe that reads line for line against upstream's list. Clause
  order within a constraint is unchanged. Commit "Keep the order a recipe
  lists its requirements in".
- **`bot.inspection` says `hint`, and is not left to the default** (§5.3,
  §9.8). On 2026-12-20 the bot dropped grayskull (conda-forge-bot#7457).
  `bot.inspection` now takes `hint`, `update` or `disabled`, the linter
  refuses every other value, and an admin migration rewrote each default
  branch's `-grayskull` and `-all` values to their stem. Of the 155
  feedstocks config names, 125 came out at `hint` and 30 at `update`, under
  which the bot now rewrites requirements from a recipe rattler-build
  generates. Ten of their twelve open bot pull requests were cut before the
  migration and still said `hint-grayskull`, which fails the linter, a check
  automerge requires, on their next push. So the switch writes `hint` from
  `update` and from every older spelling. google-cloud-redis #59, on a
  feedstock config does not name, had already failed the linter for that
  line alone, so a retired spelling of `hint` is switched on every feedstock
  swage writes to: it is the edit the migration made on the default branch,
  and it overrides nobody's choice. `update` stays a choice config makes per
  feedstock, and elsewhere `update-grayskull` and `update-all` become
  `update` by the same reasoning; four open pull requests on unnamed
  feedstocks said `update-grayskull`. Every pull request swage acts on now
  costs one read of `conda-forge.yml`. Removing the line to take the default
  was considered and not done: the default has gone between `disabled` and
  `hint` four times since September, and the migration writes `hint`, so a
  branch saying `hint` merges with the file unchanged. The key and
  `grayskull.yaml` keep their names. Commits "Write bot.inspection: hint,
  not hint-grayskull", "Switch hint-grayskull to hint on any feedstock" and
  "Respell update-grayskull as update where config does not switch it".
- **The previous version is read from a `meta.yaml` base too** (§6.4).
  flask-babel 5.0.0 dropped `pytz` and moved from poetry-core to hatchling
  on a pull request that also converted the recipe (#23). The base branch
  had no `recipe.yaml`, so there was no previous version to compare with,
  and both lines were kept as unaccounted for. The same held for every
  conversion, which only ever arrives with a version bump. The base is
  converted without the render check a pushed conversion gets, because
  nothing is written from it. Commit "Read the previous version from a base
  still on meta.yaml".
- **"In no upstream version" is said only where two were read** (§9.5). The
  same sentence covered a line neither release declares and a line whose
  earlier release was never read, as in every `audit`. On
  flask-babel it was false: 4.0.0 declared `pytz`. A reader who believes it
  goes looking for who added the line instead of what upstream dropped.
  Where no earlier release was read the finding says that, and the verdict
  is the same. Commit "Say when no earlier release was read".
- **`apply` reads a previous version from the default branch** (§6.4,
  §12.1). It was written for a release the feedstock already builds, where
  nothing was dropped. On a version bumped by hand it kept every dependency
  the new release dropped. The recipe comes from GitHub because a local
  copy of the default branch may be out of date. A default branch at a
  later version is not compared with: the checkout is then a maintenance
  branch, and a dependency only the later release declares would read as
  dropped by the earlier one. Commit "Compare a checkout with the version
  on the default branch".
- **The recipe decides whether a temporary bound is still there** (§9.5).
  Config wrote the bound whether or not the recipe had it, so removing one
  took an edit in two repositories, and swage undid the first. airflow
  dropped its pyexasol and snowflake-connector-python bounds on 2026-11-06
  and the 3.4.1 update put both back (airflow-feedstock #189). e3sm_diags
  dropped regionmask in 3.3.0, and the cached sweep of 2026-12-27 planned to
  put it back. Adding a bound still takes both edits, since only config can
  say one is meant. A loosened bound counts as dropped: writing config's
  back would be the same defect. The comparison is of versions rather than
  text, because upstream raising its floor past an exclusion drops the
  clause and not the bound. The finding holds on every rung, `auto`
  included: a workaround going away is what the entry asked to have looked
  at, and the bot can drop a line as well as a person can. It is a kind of
  its own because `recheck` asks whether a bound is still needed, and this
  one is answered by deleting the entry. Commit "Leave a temporary bound out
  once the recipe drops it".

---

## 17. Open questions

Each waits on something that has not happened. It is recorded so the
question is already asked when it does.

1. **`PER_PLATFORM` with a machine marker.** v1 stops. The grid could
   translate it: `if: win and arm64` inside a per-platform noarch artifact
   is expressible. Not done in v2 because no feedstock asks for it, and a
   rule with no feedstock behind it is a rule nobody can verify.
2. **When `migrate/` goes.** At `needs-migration: 0` or at v2.0.0, whichever
   is later. 65 feedstocks is a year of bot bumps.

---

## 18. Where v1's rules live

For a reader who wants the argument, by v1 section:

| rule | v1 |
|---|---|
| automerge is dispatched by CI status events; push before label | §2, §2.1, §2.2 |
| the recipe model, comment preservation, splicing | §3.1 |
| name resolution layers; a dependency conda-forge lacks | §3.2, §3.2.3 |
| the noarch collapse and its note | §3.3.1 |
| the arch translation; `match(python, …)`; `else:` | §3.3.1.1 |
| contradictions; `overruled_constraints` | §3.3.2, §3.3.2.1 |
| `python_min` from the pull request, never fetched | §3.3.3 |
| platform and machine markers; the fixed target set; the selector table; `noarch_platforms` | §3.3.4 |
| `built_everywhere` | §3.3.4.1 |
| one output choosing whether it is noarch | §3.3.5 |
| which lines swage owns; build strings; pinned `host` lines; the mpi pair | §3.3.6 |
| cross-compilation blocks; `pure_python_build_tools` | §3.3.6.1 |
| three kinds of removal; `retire` | §3.3.7, §3.3.8 |
| `run_constrained` is read, never authored | §3.3.9 |
| attribution's six answers; the two halves of a finding | §3.3.10 |
| an extra that disappears; self-referential extras; `exclude`; `constraints` | §3.3.11–§3.3.14 |
| discovery; which pull request | §3.4, §3.4.1 |
| API to read, clone to write | §3.5 |
| the readers | §3.6–§3.6.8 |
| the python test matrix | §3.7 |
| the config keys | §4, §4.1 |
| path A and path B; the refusals; the trust ladder | §5–§5.5 |
| ordering and formatting; maintainer comments | §6, §6.1 |
| v0→v1 | §7, §7.1 |
| the commands; `draft`; `audit`; `trust`; `completion` | §8–§8.4 |
| output; `run.json`; `explain` | §9–§9.2 |
