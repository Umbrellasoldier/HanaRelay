# HanaRelay

English | [简体中文](README.zh-CN.md)

**One assistant. Specialists on demand. No model just to check progress.**

![HanaRelay architecture](docs/architecture.svg)

You ask your personal assistant to check a draft, switch back to your code, and later ask how it is going. You should not pay a second model just to route that handoff or report progress. HanaRelay keeps routing and status checks model-free: you or your existing assistant choose the work, and HanaRelay tracks it locally in SQLite.

## Quick start

Requires Python 3.11+ on macOS or Linux, with a standard-library runtime.

```bash
git clone https://github.com/Umbrellasoldier/HanaRelay.git
cd HanaRelay
python -m hanarelay demo
python -m unittest discover -s tests -v
```

`python -m hanarelay demo` runs offline in a temporary directory using real text statistics and SHA-256, with no keys or network.

## Walkthrough: independent draft check

Named profiles are optional and require a separately configured Hermes Agent CLI. Read [the operator guide](docs/operations.md) before connecting.

Say you are sanity-checking a rollout note before sharing it with your team. Assuming two existing trusted profiles, `writer` and `critic`:

```bash
python -m hanarelay init writer critic
printf '%s' 'Our rollout targets ten labs. Challenge the assumptions.' | python -m hanarelay submit draft-1 --role writer --review critic --background
python -m hanarelay status draft-1
python -m hanarelay result draft-1
```

`init` records an allowlist of names. It never creates a profile. The worker checks the profile at dispatch. On submission, the input is frozen, so `critic` evaluates that exact same brief independently rather than reacting to `writer`'s reply. Pass `--role` twice for two independent opinions. Use `--split` to give each specialist a different question.

Wait for `ready` before accepting a result. If a receipt is missing, check the [recovery steps](docs/operations.md#recover-a-job) instead of sending the request again.

## Why it is different

- **No router model:** Neither routing nor status checks call a model; your existing assistant or you pick the work.
- **Idempotent SQLite jobs:** Every job uses SQLite and an explicit idempotency key (`draft-1`). Replaying an identical spec returns the existing record.
- **Shared capacity:** Groups of jobs share capacity, capped at two concurrent slots per local ledger.
- **Controlled stop and ambiguity:** Pause stops new steps, cancel fences stale results, and ambiguous execution is held instead of automatically retried.
- **Explicit gates:** Budgets control admissions through estimates, and local export requires operator acceptance.

## What is not provided

- **No sandbox:** HanaRelay is a trusted local CLI; private state may store prompts and replies.
- **No provider billing cap:** Calls already sent may still be billed after a pause or cancel, and admission estimates are not a provider spend cap.
- **No external publishing or automatic outbound chat:** Named profiles still send their prompts to their configured providers.
- **No cloud service or UI:** Local CLI only.

[Connect an assistant](skills/hanarelay/SKILL.md) · [Design notes](docs/design.md) · [MIT license](LICENSE)

HanaRelay is an independent project and is not part of Hermes or DeepSeek.
