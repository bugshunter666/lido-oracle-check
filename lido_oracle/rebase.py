"""Model of Lido's positive token rebase limiter and the vault/burn balance checks.

Transcribed from:
  contracts/0.8.9/lib/PositiveTokenRebaseLimiter.sol   (initLimiterState, increaseEther,
                                                        decreaseEther, getSharesToBurnLimit)
  contracts/0.8.9/sanity_checks/OracleReportSanityChecker.sol
      _checkWithdrawalVaultBalance / _checkELRewardsVaultBalance / _checkSharesRequestedToBurn

The limiter is the part of a report that decides how much of a positive rebase actually lands:
reported CL growth and EL rewards are consumed up to a cap derived from `maxPositiveTokenRebase`,
and anything above it is silently not applied (increaseEther returns only what it consumed). The
sanity checker's job is to catch reports whose stated vault and burn figures do not match on-chain
state before that math runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

LIMITER_PRECISION_BASE = 10**9
UNLIMITED_REBASE = 2**64 - 1


class LimitError(ValueError):
    pass


@dataclass
class LimiterState:
    positive_rebase_limit: int
    pre_total_pooled_ether: int
    pre_total_shares: int
    current_total_pooled_ether: int = 0
    max_total_pooled_ether: int = 0

    @classmethod
    def init(cls, rebase_limit: int, pre_total_pooled_ether: int, pre_total_shares: int) -> "LimiterState":
        if rebase_limit == 0:
            raise LimitError("TooLowTokenRebaseLimit")
        if rebase_limit > UNLIMITED_REBASE:
            raise LimitError("TooHighTokenRebaseLimit")
        limit = rebase_limit
        if pre_total_pooled_ether == 0:
            limit = UNLIMITED_REBASE
        state = cls(
            positive_rebase_limit=limit,
            pre_total_pooled_ether=pre_total_pooled_ether,
            pre_total_shares=pre_total_shares,
            current_total_pooled_ether=pre_total_pooled_ether,
        )
        state.max_total_pooled_ether = (
            (2**256 - 1)
            if limit == UNLIMITED_REBASE
            else pre_total_pooled_ether + (limit * pre_total_pooled_ether) // LIMITER_PRECISION_BASE
        )
        return state

    @property
    def unlimited(self) -> bool:
        return self.positive_rebase_limit == UNLIMITED_REBASE

    def is_limit_reached(self) -> bool:
        return self.current_total_pooled_ether >= self.max_total_pooled_ether

    def decrease_ether(self, amount: int) -> None:
        if self.unlimited:
            return
        if amount > self.current_total_pooled_ether:
            raise LimitError("NegativeTotalPooledEther")
        self.current_total_pooled_ether -= amount

    def increase_ether(self, amount: int) -> int:
        """Returns the amount actually consumed, which is what the report applies."""
        if self.unlimited:
            return amount
        previous = self.current_total_pooled_ether
        self.current_total_pooled_ether = min(previous + amount, self.max_total_pooled_ether)
        return self.current_total_pooled_ether - previous

    def shares_to_burn_limit(self) -> int:
        if self.unlimited:
            return self.pre_total_shares
        if self.is_limit_reached():
            return 0
        limit_plus_one = self.positive_rebase_limit + LIMITER_PRECISION_BASE
        rate = (self.current_total_pooled_ether * LIMITER_PRECISION_BASE) // self.pre_total_pooled_ether
        return self.pre_total_shares * (limit_plus_one - rate) // limit_plus_one


@dataclass
class RebaseReport:
    pre_cl_balance: int
    post_cl_balance: int
    withdrawal_vault_balance: int
    el_rewards_vault_balance: int
    shares_requested_to_burn: int
    ether_to_lock_for_withdrawals: int
    new_shares_to_burn_for_withdrawals: int


@dataclass
class RebaseResult:
    withdrawals: int
    el_rewards: int
    shares_from_withdrawal_queue_to_burn: int
    shares_to_burn: int
    uncounted_cl_growth: int          # CL growth the limiter refused to apply
    uncounted_el_rewards: int         # EL rewards the limiter refused to apply
    limit_reached: bool


def apply_report(
    report: RebaseReport,
    rebase_limit: int,
    pre_internal_ether: int,
    pre_internal_shares: int,
) -> RebaseResult:
    """`_checkTokenRebase`'s limiter flow, including the consumed-amount bookkeeping."""
    limiter = LimiterState.init(rebase_limit, pre_internal_ether, pre_internal_shares)

    cl_delta = report.post_cl_balance - report.pre_cl_balance
    if cl_delta < 0:
        limiter.decrease_ether(-cl_delta)
        cl_growth = 0
    else:
        cl_growth = cl_delta

    consumed_cl = limiter.increase_ether(cl_growth) if cl_growth else 0
    withdrawals = limiter.increase_ether(report.withdrawal_vault_balance)
    el_rewards = limiter.increase_ether(report.el_rewards_vault_balance)

    simulated = min(limiter.shares_to_burn_limit(), report.shares_requested_to_burn)
    limiter.decrease_ether(report.ether_to_lock_for_withdrawals)
    shares_to_burn = min(
        limiter.shares_to_burn_limit(),
        report.new_shares_to_burn_for_withdrawals + report.shares_requested_to_burn,
    )

    return RebaseResult(
        withdrawals=withdrawals,
        el_rewards=el_rewards,
        shares_from_withdrawal_queue_to_burn=shares_to_burn - simulated,
        shares_to_burn=shares_to_burn,
        uncounted_cl_growth=cl_growth - consumed_cl,
        uncounted_el_rewards=report.el_rewards_vault_balance - el_rewards,
        limit_reached=limiter.is_limit_reached(),
    )


def check_vault_and_burn(
    actual_withdrawal_vault_balance: int,
    reported_withdrawal_vault_balance: int,
    actual_el_rewards_vault_balance: int,
    reported_el_rewards_vault_balance: int,
    actual_shares_requested_to_burn: int,
    reported_shares_requested_to_burn: int,
) -> Optional[str]:
    """The three pure checks the sanity checker runs before the limiter math."""
    if reported_withdrawal_vault_balance > actual_withdrawal_vault_balance:
        return f"IncorrectWithdrawalsVaultBalance({actual_withdrawal_vault_balance})"
    if reported_el_rewards_vault_balance > actual_el_rewards_vault_balance:
        return f"IncorrectELRewardsVaultBalance({actual_el_rewards_vault_balance})"
    if reported_shares_requested_to_burn > actual_shares_requested_to_burn:
        return f"IncorrectSharesRequestedToBurn({actual_shares_requested_to_burn})"
    return None
