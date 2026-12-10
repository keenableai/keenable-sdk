## What and why

<!-- What changes for SDK users, and why. -->

## Checks

- [ ] CI is green on every language leg. A red check is fixed in this PR, not merged around (dependency bumps included).
- [ ] The change is in all four SDKs (Python, TypeScript, Go, Rust), with tests in each, or this PR says why not.
- [ ] Behavior that must match across SDKs is a shared case in `scripts/conformance/cases/`, regenerated with `node scripts/conformance/sync.ts`.
- [ ] CHANGELOG `Unreleased` entry in each changed SDK.
- [ ] Public behavior changed: docs PR in keenable-external-docs: <!-- link, or "no public change" -->
