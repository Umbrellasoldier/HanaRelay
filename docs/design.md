# Why the assistant stays in charge

A progress question needs a lookup, not another planning session. The assistant already understands the conversation. It chooses whether to answer, run local code or hand a brief to a specialist. `route` maps a caller-supplied intent to a path. It does not classify natural language. The optional [assistant skill](../skills/hanarelay/SKILL.md) explains that decision.

## What crosses each boundary

| Boundary | Data | Decision |
| --- | --- | --- |
| Assistant to ledger | Short evidence, briefs, roles, budget and a stable key | Admit once or report a conflict |
| Ledger to worker | One role, shared evidence and only that role’s brief | Claim at most two steps per ledger and one per named profile |
| Worker to ledger | Answer and measured usage, or an uncertain outcome | Reject stale leases and block automatic replay |
| Ledger to reviewer | Same evidence, separate question | Require an explicit pass when requested |
| Operator to export | Independently verified text | Bind one local filename and compare the written bytes |

SQLite serializes claims and state changes with `BEGIN IMMEDIATE`. The network call happens outside the transaction. Background runners check the ledger in code, not with a model. A runner admits work for up to 450 seconds, then waits for any step already claimed. The limit applies to valid leases in **one ledger**, not to every process on the machine. A timed-out provider request may still complete elsewhere.

## What can fail

The caller supplies the job key. Reusing a key with different evidence or roles fails. A different key is a different job. A cancelled generation cannot accept late outputs. A crash after a claim can leave work on hold even if no request reached the provider. That is the cost of refusing to guess whether it is safe to resend.

The two built-in checks are deterministic. Named jobs depend on Hermes, its local session schema and the profiles you trust. Workspaces and prompts are not OS security boundaries. Reviewers may share provider infrastructure or memories outside the ledger. No part of this design proves factual correctness, provider cost savings, or exactly-once remote execution.

## Influences

The split between a responsive front desk and longer tasks draws on the [DeepSeek Harness Team research prototype](https://github.com/deepseek-ai/dsh-superagent-prototype). The assistant retains the user-facing answer, as in the [manager pattern](https://developers.openai.com/api/docs/guides/agents/orchestration). HanaRelay is a separate implementation. It uses local [Hermes profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles), not a hosted orchestration service.
