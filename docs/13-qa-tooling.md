# QA tooling evaluation: Hypothesis and Promptfoo

Reviewed before adding anything to the application. The decision rule was simple:
a tool is adopted only if it improves this repository's deterministic gate without
weakening security or adding an unsupported runtime.

## Hypothesis

**Decision: adopted for dev-only property tests.**

| Check | Result |
|---|---|
| License | MPL-2.0 (permissive, file-level copyleft; compatible with this MIT app) |
| Version used | `hypothesis>=6.100,<7.0` (installed 6.170.27) |
| Runtime | Python 3.11+ (project supports 3.11–3.14); wheel installed on this venv |
| Dependencies | `sortedcontainers` only (pure Python) |
| Maintenance | Actively maintained, frequent releases, large user base |
| Security | No known pip advisories at review time; dev-only, never imported by the app at runtime |
| Fit | Excellent for the pure parsers that decide social/resend/time/clock intent |

Where it is used:

- `backend/tests/test_property_parsing.py` (9 property tests) fuzzes
  `is_social_acknowledgement`, `wants_resend`, `parse_time_slot` and
  `parse_clock_label` with arbitrary Unicode.
- Properties assert no crashes, no out-of-range slot, well-formed clock labels,
  case-insensitive resend intent, and that any message containing a digit is
  never dismissed as pure social chatter.
- It is a `[dev]` optional dependency, so production installs do not pull it in.

## Promptfoo

**Decision: not adopted; kept as an external, optional tool only.**

| Check | Result |
|---|---|
| License | MIT (fine for evaluation) |
| Runtime | Node.js 22.22+ required |
| Dependencies | Large npm tree; config files can execute JavaScript |
| Security | Test configs run unsandboxed; needs supply-chain review for this repo |
| Fit | Poor for auth, CSRF, SQLite state and deterministic mock-mode assertions |

Reasons:

1. The app is a single Python/FastAPI service. Adding Node.js, `package.json` or a
   second toolchain would violate the project constraint and expand the attack
   surface for a small booking bot.
2. Promptfoo is strongest at comparing model prompts/outputs. The risk here is
   **state correctness** (booking, dispatch, driver, admin agreement), which the
   Python harness already asserts directly against the database and HTTP API.
3. Promptfoo config can run arbitrary JavaScript. That is unnecessary risk for a
   gate that must run unattended.

If the client later wants live-model prompt regression, run Promptfoo outside this
repository against exported transcripts; do not add it to the app or CI gate.

## Resulting test surface

| Layer | Tool | What it proves |
|---|---|---|
| Example/unit/integration | pytest | Auth, webhook, dispatch, admin/driver APIs, migrations |
| Property-based | Hypothesis | Parsers never crash or emit invalid values on arbitrary text |
| Scenario simulation | `backend.qa.simulation` | 21 isolated end-to-end conversations with real state assertions |
| Lint/types | Ruff, mypy | Style and static correctness |
