## What and why

<!-- What changes for SDK users, and why. One kind of change per pull request. -->

## Checks

See [CONTRIBUTING.md](https://github.com/keenableai/keenable-sdk/blob/main/CONTRIBUTING.md).

- [ ] CI is green on every language leg. A red check is fixed in this PR, not merged around (dependency bumps included).
- [ ] The change is in all four SDKs (Python, TypeScript, Go, Rust), with tests in each, or this PR says why not.
- [ ] Behavior that must match across SDKs is a shared case in `scripts/conformance/cases/`, regenerated with `node scripts/conformance/sync.ts`.
- [ ] Error catalog changes synced with `node scripts/error-contract/sync.ts ../keenable-backend-ts/docs/error-catalog.json` (path to your backend checkout).
- [ ] CHANGELOG `Unreleased` entry in each changed SDK.
- [ ] A renamed or removed public name keeps a deprecated alias that warns; a breaking change has migration notes in the changelog.
- [ ] README, `examples/` and `docs/partners/` updated where the change affects them.
- [ ] Public behavior changed or version bumped: docs PR in keenable-external-docs: <!-- link, or "no public change" -->
- [ ] No API keys, tokens or `.env` files in the diff.

## Tests

<!-- The suites you ran, per language, and their result. -->
