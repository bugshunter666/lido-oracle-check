"""A faithful model of Lido's accounting-oracle CL balance decrease check.

Transcribed from `OracleReportSanityChecker.sol` (lidofinance/core, contracts/0.8.9/sanity_checks):

  _checkCLBalanceDecrease        (line ~1118)
  _calcWindowDiff                (line ~1200)
  _findWindowBaselineIndex       (line ~1232)
  _askSecondOpinion              (line ~1251)

The point of the model is the gap described in lidofinance/core#1968: the window
decrease is measured on `postCLBalance` (validators + pending deposits), but the
second opinion is asked about `postCLValidatorsBalance` (validators only), and
the pending part is never authenticated anywhere. A report can therefore lose
pending balance beyond the allowance and still be confirmed.

Everything here is arithmetic the contract performs; nothing is inferred.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

MAX_BASIS_POINTS = 10_000
GWEI = 10**9


@dataclass
class ReportData:
    """One stored snapshot, as `_addReportData` stores it."""

    timestamp: int
    cl_balance: int          # validators + pending deposits
    deposits: int
    cl_withdrawals: int


@dataclass
class CheckParams:
    """The fields `CLBalanceDecreaseCheckParams` carries into the check."""

    pre_cl_balance: int
    post_cl_balance: int                 # validators + pending
    post_cl_validators_balance: int      # validators only
    deposits: int
    time_elapsed: int
    max_cl_balance_decrease_bp: int
    withdrawal_vault_balance: int
    cl_balance_oracles_error_upper_bp_limit: int


@dataclass
class SecondOpinion:
    cl_oracle_balance_gwei: int
    oracle_withdrawal_vault_balance: int
    success: bool = True


@dataclass
class Outcome:
    reverted: bool = False
    reason: Optional[str] = None
    actual_diff: int = 0
    max_allowed_diff: int = 0
    second_opinion_asked: bool = False
    pending_unauthenticated: int = 0
    notes: List[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.reverted:
            return f"reverted: {self.reason}"
        if self.second_opinion_asked:
            return (
                f"accepted via second opinion; {self.pending_unauthenticated} of pending balance "
                f"was never compared (actual diff {self.actual_diff} > allowed {self.max_allowed_diff})"
            )
        return f"accepted; no window breach (actual diff {self.actual_diff}, allowed {self.max_allowed_diff})"


def find_window_baseline_index(report_data: List[ReportData], window_seconds: int) -> int:
    """`_findWindowBaselineIndex`: earliest snapshot inside the window, else nearest anchor."""
    last = len(report_data) - 1
    last_ts = report_data[last].timestamp
    window_start = last_ts - window_seconds
    baseline = last
    while baseline > 0:
        previous = baseline - 1
        if report_data[previous].timestamp < window_start:
            break
        baseline = previous
    # anchor rule: if the latest report is the only one inside the window, take the nearest
    # pre-window snapshot so a long reporting gap cannot reset the baseline
    if baseline == last and last > 0 and report_data[last].timestamp >= window_start:
        return last - 1
    return baseline


def calc_window_diff(
    max_decrease_bp: int, post_cl_balance: int, report_data: List[ReportData], window_seconds: int
) -> tuple[int, int]:
    """`_calcWindowDiff`, including the (0, 0) short-circuits."""
    if not report_data:
        return 0, 0
    last = len(report_data) - 1
    baseline = find_window_baseline_index(report_data, window_seconds)

    baseline_balance = report_data[baseline].cl_balance
    total_deposits = 0
    total_withdrawals = 0
    for i in range(baseline + 1, last + 1):
        total_deposits += report_data[i].deposits
        total_withdrawals += report_data[i].cl_withdrawals

    adjusted = baseline_balance + total_deposits
    if adjusted <= total_withdrawals:
        return 0, 0
    expected = adjusted - total_withdrawals
    if expected <= post_cl_balance:
        return 0, 0
    actual = expected - post_cl_balance
    allowed = expected * max_decrease_bp // MAX_BASIS_POINTS
    return actual, allowed


def ask_second_opinion(
    params: CheckParams, opinion: SecondOpinion
) -> Optional[str]:
    """`_askSecondOpinion`. Returns the revert reason, or None when it confirms."""
    if not opinion.success:
        # the contract skips the comparison when the second opinion call fails
        return None
    cl_balance_wei = opinion.cl_oracle_balance_gwei * GWEI
    if cl_balance_wei < params.post_cl_validators_balance:
        return (
            "NegativeRebaseFailedCLBalanceMismatch: second opinion "
            f"{cl_balance_wei} below reported validators balance {params.post_cl_validators_balance}"
        )
    if (
        MAX_BASIS_POINTS * (cl_balance_wei - params.post_cl_validators_balance)
        > params.cl_balance_oracles_error_upper_bp_limit * cl_balance_wei
    ):
        return (
            "NegativeRebaseFailedCLBalanceMismatch: second opinion "
            f"{cl_balance_wei} differs from {params.post_cl_validators_balance} by more than "
            f"{params.cl_balance_oracles_error_upper_bp_limit} bp"
        )
    if opinion.oracle_withdrawal_vault_balance != params.withdrawal_vault_balance:
        return "NegativeRebaseFailedWithdrawalVaultBalanceMismatch"
    return None


def check_report(
    params: CheckParams,
    report_data: List[ReportData],
    opinion: Optional[SecondOpinion] = None,
    window_seconds: int = 36 * 24 * 60 * 60,
    cl_withdrawals: int = 0,
) -> Outcome:
    """Run the decrease check the way `_checkCLBalanceDecrease` does.

    `report_data` must already contain the snapshot for this report (the contract
    stores it before checking), exactly as `_addReportData` would.
    """
    outcome = Outcome()

    if params.pre_cl_balance <= params.post_cl_balance:
        outcome.notes.append("no decrease: pre <= post, check returns early")
        return outcome

    decrease = params.pre_cl_balance - params.post_cl_balance
    if decrease <= cl_withdrawals:
        outcome.notes.append("decrease covered by CL withdrawals, check returns early")
        return outcome

    actual, allowed = calc_window_diff(
        params.max_cl_balance_decrease_bp, params.post_cl_balance, report_data, window_seconds
    )
    outcome.actual_diff = actual
    outcome.max_allowed_diff = allowed
    if actual == 0:
        outcome.notes.append("window diff is zero, nothing to check")
        return outcome
    if actual <= allowed:
        outcome.notes.append("within the window allowance")
        return outcome

    if opinion is None:
        outcome.reverted = True
        outcome.reason = f"IncorrectCLBalanceDecrease({actual}, {allowed})"
        return outcome

    outcome.second_opinion_asked = True
    pending = params.post_cl_balance - params.post_cl_validators_balance
    reason = ask_second_opinion(params, opinion)
    if reason:
        outcome.reverted = True
        outcome.reason = reason
        return outcome
    outcome.pending_unauthenticated = pending
    return outcome
