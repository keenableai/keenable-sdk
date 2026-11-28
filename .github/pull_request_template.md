## What and why

<!-- What changes for SDK users, and why. -->

## Checks

- [ ] CI is green on every language leg. A red check is fixed in this PR, not merged around (dependency bumps included).
- [ ] A new option, method, model field or error type is in all four SDKs (Python, TypeScript, Go, Rust) in this PR, with tests in each (AGENTS.md). Not applicable only when the PR adds none of them.
- [ ] Behavior that must match across SDKs is a shared case in `scripts/conformance/cases/`, regenerated with `node scripts/conformance/sync.ts`.
- [ ] CHANGELOG `Unreleased` entry in each changed SDK.
- [ ] Public behavior changed: docs PR in keenable-external-docs: <!-- link, or "no public change" -->
