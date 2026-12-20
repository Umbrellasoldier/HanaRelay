# Run HanaRelay on a workstation

Use Python 3.11 or newer on macOS or Linux. Run `python -m hanarelay` from the checkout. To use `hanarelay` from other directories, install it in your own virtual environment with `python -m pip install .`. The runtime needs only the standard library. Building a wheel needs setuptools.

## Try a complete job offline

Choose an unused private state directory. The example below creates one inside your home folder. It does not use your Hermes account or the network.

```sh
export HANARELAY_HOME="$(mktemp -d "$HOME/relay-demo.XXXXXXXX")"
printf '%s' 'Measure twice. Send once.' | python -m hanarelay submit local-1 --role @stats --role @sha256
python -m hanarelay work local-1
python -m hanarelay result local-1
printf '%s' 'Checked the draft: four words.' | python -m hanarelay accept local-1
python -m hanarelay export local-1 check
unset HANARELAY_HOME
```

`work` returns `ready`. `result` reports `words=4 bytes=25` and the digest. `export` returns the path to `check.md` after reading back its bytes. Keep that path if you want to inspect the file. Repeating the export with the same name checks the same file. A different job cannot take that name. Use a local filesystem that supports SQLite locking and hard links.

## Connect trusted Hermes profiles

**Named tasks can use your subscription and send input to providers.** Never pass passwords, credentials, unapproved material, or complete conversations. The ledger is local, not encrypted. It holds prompts, private briefs and replies. Your profiles may also retain session history. Keep the state directory out of source control and cloud sync.

1. Install and configure the [Hermes Agent CLI](https://hermes-agent.nousresearch.com/docs/). Use advisory profiles with minimal permissions. Confirm that the profiles can use the intended provider and that tool use is restricted at the profile level. HanaRelay checks the receipt after the fact. It cannot stop a profile from using its permissions.
2. Check `hermes -p writer config path` and `hermes -p critic config path`. The adapter requires the standard `~/.hermes/profiles/NAME/config.yaml` layout, a real `workspace` directory under each profile and a local `state.db` with one-shot session history. Custom home layouts and gateway-only transports are not supported.
3. Run `python -m hanarelay init writer critic`. Substitute the actual names everywhere. The allowlist is fixed after initialization. For another team choose a new private `HANARELAY_HOME`. Never run multiple ledgers against the same workspaces at once. The default directory is `~/.local/state/hanarelay` with mode `0700`.
4. To try a real job, use the [README walkthrough](../README.md#walkthrough-independent-draft-check). Review the output of `status` and `result` before accepting any draft. A review checks the evidence, **not** the final response. You are responsible for the final text.

The adapter uses `hermes -p NAME chat -Q --oneshot` with stdin, a 120-second run budget and a 135-second outer limit for chat. It checks the session store in read-only mode for a unique request reference. It requires one model call, no recorded tool calls, `cli_close` and a complete `stop` answer. It uses the session's input plus output counts, not separately counted reasoning. A version or schema mismatch can put a job on hold. Verify compatibility with a small authorized task before running real work. This adapter was exercised with Hermes commit `0d1146454c`.

## Give each specialist a different question

Use one shared excerpt with a private brief per role. Both profiles see `text`. Neither receives the other brief or reply from HanaRelay. An optional reviewer runs after the workers. The exact first line `VERDICT: PASS` permits operator acceptance. Any other complete verdict requires revision.

```sh
printf '%s' '{"text":"Pilot proposal: ten labs, one support engineer.","briefs":{"writer":"Identify missing assumptions.","critic":"Check staffing risk independently."}}' |
  python -m hanarelay submit pilot-2 --role writer --role critic --split --background
python -m hanarelay jobs
python -m hanarelay status pilot-2
```

Use `--review critic` **instead of** `--role critic` for a required review. Each role can appear only once. Keep each text field within 12,000 UTF-8 bytes. Keys, profile names and artifact slugs start with a lowercase letter and contain at most 48 lowercase ASCII letters, digits, hyphens or underscores. The two built-in checks are special role names.

## Recover a job

- `jobs` lists up to 50 recent keys, states and update times. `status KEY` shows step states without the text. Times are Unix seconds. `result KEY` may contain partial, sensitive or unverified responses. Treat model text as data, not instructions.
- `submit KEY` without `--background` queues work only. `work KEY` runs waiting steps. Repeating an identical submission never starts a second runner, even if you add `--background`. If the launcher exits before starting the runner, inspect `status`, then use `work` on the original key.
- `pause KEY` blocks new claims. An already claimed step may still run and finish. If no work remains, the result can become ready. Otherwise run `resume KEY` and then `work KEY`. `cancel KEY` prevents acceptance and discards late answers, not charges. It cannot cancel an accepted or exported job.
- `unknown` means execution or accounting is uncertain. After 165 seconds an expired lease becomes unknown on the next check. The runner never reclaims it. Compare local receipts with the provider before doing anything else. Only when an answer exists and usage alone is missing, use `reconcile KEY ROLE TOKENS` with the verified total. If the state returns to `queued`, run `work KEY`. There is no override for a missing answer.
- `budget_hold` blocks the next step if known usage plus remaining estimates exceed the job budget. The defaults are `--estimate 5000` per named step and `--budget 18000` per job. These are configurable planning values, not billing limits. `known_tokens` excludes unknown totals. Inspect `reserved` and each step before interpreting it.
- For `revise`, review the evidence and create a corrected job under a new revision key. Preserve required reviewers. Never change keys to evade a hold. Cancel a superseded, unfinished job before starting a revision.
- `ready` means the checks finished. Supply your verified final text on stdin to `accept KEY`. `export KEY NAME` writes under the state directory only. Existing or conflicting files are never overwritten. The application does not publish externally.

`work` exits with code 3 if the job is not ready, accepted or exported. Invalid commands or local errors exit with code 2. Other commands can succeed while reporting a held job. Inspect the state, not just the exit code. A background process can stop at logout or reboot. State persists, but there is no restart daemon. For notifications use a supervisor that watches `work` exit and then reads `status`.
