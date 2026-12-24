# lido-oracle-check

Audit a Lido accounting-oracle report against the CL balance decrease check before it is submitted — and see what the second opinion does **not** compare.

Transcribed from `OracleReportSanityChecker.sol` (lidofinance/core, `contracts/0.8.9/sanity_checks`): `_checkCLBalanceDecrease`, `_calcWindowDiff`, `_findWindowBaselineIndex`, `_askSecondOpinion`.

## The gap it makes visible

The sliding-window decrease check measures `postCLBalance`, which is validators **plus pending deposits**. When the window breach is real, the check hands the second opinion `postCLValidatorsBalance` — validators only. Nothing compares the pending part, so a report can lose pending balance beyond the allowance and still be confirmed.

That is the mechanism reported in [lidofinance/core#1968](https://github.com/lidofinance/core/issues/1968) (closed 2026-09-11). This tool exists so the behaviour is visible and testable on every future change to the sanity checker, and so an oracle committee can audit a report offline before submitting it.

## Usage

```bash
make test
python3 -m lido_oracle.cli examples/pending_gap.json
```

Input is one JSON document: the check parameters, the window snapshots the contract would hold, and optionally the second opinion.

```json
{
  "params": {"pre_cl_balance": "...", "post_cl_balance": "...", "post_cl_validators_balance": "...",
             "deposits": 0, "time_elapsed": 86400, "max_cl_balance_decrease_bp": 100,
             "withdrawal_vault_balance": "...", "cl_balance_oracles_error_upper_bp_limit": 50},
  "window": [{"timestamp": 0, "cl_balance": "...", "deposits": 0, "cl_withdrawals": 0}],
  "opinion": {"cl_oracle_balance_gwei": 850000000000, "oracle_withdrawal_vault_balance": "...", "success": true}
}
```

Output reports whether the report reverts, the window diff against the allowance, whether the second opinion was asked, and how much pending balance escaped it.

Exit codes: `0` accepted with nothing unauthenticated, `1` reverted **or** pending balance escaped the second opinion, `2` malformed input. The example above exits 1 with `pending_unauthenticated: 50000000000000000000`.

## What it models, and what it does not

* `lido_oracle/checks.py` — the CL balance decrease check: the early returns, the window baseline rule
  (including the pre-window anchor), the deposits/withdrawals adjustment, the allowance, and the three
  second-opinion comparisons (balance below report, difference beyond the error limit, withdrawal-vault
  mismatch).
* `lido_oracle/rebase.py` — the positive token rebase limiter (`initLimiterState`, `increaseEther`,
  `decreaseEther`, `getSharesToBurnLimit`) and the three pure checks that run before it: withdrawal
  vault, EL rewards vault, and shares requested to burn. The limiter returns only what it consumed, so
  the model reports how much reported growth was silently not applied.
* Does not model: the share-rate simulation, the burner's internal accounting, or any state outside
  these paths. It is a model of named functions, not a full report validator.

## Status

26 unit tests, green: the decrease check (early returns, window math, anchor rule, breach path, the
#1968 scenario, each second-opinion revert) and the limiter (percentage cap, partial consumption,
unlimited rebase, negative pooled ether, shrinking shares-to-burn limit) plus the three vault and burn
checks.

## License

MIT.
