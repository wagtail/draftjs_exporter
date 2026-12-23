---
description: "Test strategy for draftjs_exporter: unit, integration and snapshot tests, property-based tests with Hegel, and coverage targets."
---

# Test strategy

We aim for 100% test coverage on all changes, with coverage at multiple layers. Tests are run with `pytest` and configured in `pyproject.toml`.

## Test organization

Tests mirror the source layout:

- `tests/test_<module>.py` – unit tests for each module under `draftjs_exporter/`.
- `tests/engines/test_engines_*.py` – engine-specific unit tests.
- `tests/markdown/test_*.py` – markdown-specific unit tests (auto-switch to the MARKDOWN engine via `conftest.py`).
- `tests/utils/test_*.py` – utility tests.

## Types of tests

The project has a layered test suite to increase the opportunities to catch bugs.

- **Unit tests** – individual classes and functions in isolation (most test files). Use `unittest.TestCase` style with `setUp`/`tearDown`.
- **Integration tests** – `test_output.py` exercises the full pipeline end-to-end with complex content states (49 KB, 1284 lines).
- **Data-driven / snapshot tests** – `test_exports.py` reads `test_exports.json` at module load time via a custom metaclass (`ExportsTestMeta`) and dynamically generates test methods for every engine × test case combination. Add a new test case to `test_exports.json` when you want to verify output across all engines.
- **Engine difference tests** – `test_engines_differences.py` compares outputs between engines to catch regressions.
- **Property-based tests** – `test_properties.py` generates many `ContentState` inputs and checks invariants that should hold for any input, rather than asserting on hand-picked examples. See [Property-based tests](#property-based-tests) below.

## Writing tests

- Add unit tests alongside the module you are changing, following the existing patterns.
- Add cross-engine test cases to `test_exports.json` when adding or modifying output behavior. Each test case needs a `label`, a `content_state`, and expected `output` for all five engines.
- All output changes should be covered with unit tests, and integration tests, and snapshot tests.

## Property-based tests

The rendering pipeline's core logic – merging overlapping `inlineStyleRanges`/`entityRanges` into ordered commands (`HTML.build_commands`/`build_command_groups`), and nesting blocks into wrappers by depth (`WrapperState`) – is an interval/tree algorithm, exactly the kind of code where example-based tests miss offset and overlap combinations nobody thought to write down. Property-based tests with [Hegel](https://hegel.readthedocs.io/en/latest/) complement the example-based tests above by generating many `ContentState` inputs and checking invariants that should hold for any of them.

- **Where things live** – `tests/strategies.py` has the shared Hegel generators (`content_states()`, `blocks()`, `style_range()`, `entity_ranges()`); `tests/test_properties.py` has the properties themselves, grouped by what they check.
- **What we check today**:
  - **Crash safety** – `HTML.render()` must not raise on any structurally valid `ContentState`, across all five engines. `ContentState` often comes from a database or an API rather than the editor in front of you, so the exporter degrades gracefully instead of crashing on edge cases like empty text, zero-length ranges, unicode, or deep nesting. The [ContentState contract](architecture.md#contentstate-contract) defines what "structurally valid" tolerates, and what the exporter refuses instead.
  - **Algorithm invariants** – `HTML.build_command_groups` must never drop or duplicate a character of block text, checked directly against the command-grouping output rather than through rendered HTML, so a failure points at the algorithm instead of at engine-specific serialization.
  - **Import and filtering** – Markdown round-trips preserve supported block types and text. Filtering preserves valid range bounds and entity references.
  - **Inline formatting** – For each character, a reference model reads the input ranges and predicts its styles and link. The test compares those predictions with the character's ancestors in the parsed output of each HTML engine. This catches shifted or missing formatting even when the rendered text is intact.
- **Realistic input, not adversarial fuzzing** – strategies are scoped to input a Draft.js editor could plausibly produce, not arbitrary bytes. For example, entity ranges are generated non-overlapping (in Draft.js's model, each character belongs to at most one entity), and control characters/lone surrogates are excluded from generated text. When a generated case doesn't reflect realistic input, narrow the strategy rather than special-casing the exporter to tolerate it.
- **When Hegel finds a failing example**, it shrinks it to a smaller reproduction and prints it in the test failure. First decide whether it represents realistic input:
  - If it's a real bug on realistic input, fix the exporter and pin the shrunk example as a permanent regression with `@hegel.explicit_test_case(...)` below `@hegel.test`. Pass the recorded values in the order the test draws them.
  - If it's unrealistic input a Draft.js editor could never produce, narrow the generating strategy in `tests/strategies.py` instead of loosening the exporter's behavior, and add a comment explaining the constraint (see the entity-range non-overlap note in `strategies.py` for an example).
- **Local vs. CI case budgets** – Hegel uses up to 100 generated cases per property in its local profile. GitHub Actions automatically selects the `ci` profile, whose budget is set to 500 in `hegel.toml`. Use `just test tests/test_properties.py --hegel-profile=ci` to run that profile locally or `HEGEL_TEST_CASES=5000 just test tests/test_properties.py` to search more broadly.
- **The `.hegel/examples/` database** (git-ignored) caches failing cases locally between runs. Pin regressions with explicit test cases so they run on every machine and are visible in code review.
- **Where not to reach for property-based tests** – configuration/mapping modules (`options.py`, `defaults.py`) are static and already checked exhaustively by type checkers; property tests add little there. Use property tests where generated inputs exercise interactions in rendering, importing, or filtering.
