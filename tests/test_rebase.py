import unittest

from lido_oracle.rebase import (
    LIMITER_PRECISION_BASE,
    UNLIMITED_REBASE,
    LimiterState,
    LimitError,
    RebaseReport,
    apply_report,
    check_vault_and_burn,
)

ETH = 10**18
BP = LIMITER_PRECISION_BASE


class LimiterStateTests(unittest.TestCase):
    def test_rejects_zero_and_too_high_limits(self):
        with self.assertRaises(LimitError):
            LimiterState.init(0, 100 * ETH, 100 * ETH)
        with self.assertRaises(LimitError):
            LimiterState.init(UNLIMITED_REBASE + 1, 100 * ETH, 100 * ETH)

    def test_limit_is_a_percentage_of_pre_balance(self):
        state = LimiterState.init(BP // 100, 1_000 * ETH, 1_000 * ETH)   # 1%
        self.assertEqual(state.max_total_pooled_ether, 1_010 * ETH)

    def test_increase_consumes_only_up_to_the_limit(self):
        state = LimiterState.init(BP // 100, 1_000 * ETH, 1_000 * ETH)
        self.assertEqual(state.increase_ether(5 * ETH), 5 * ETH)
        self.assertEqual(state.increase_ether(20 * ETH), 5 * ETH)        # only 5 more fit
        self.assertTrue(state.is_limit_reached())

    def test_unlimited_rebase_consumes_everything(self):
        state = LimiterState.init(UNLIMITED_REBASE, 1_000 * ETH, 1_000 * ETH)
        self.assertEqual(state.increase_ether(500 * ETH), 500 * ETH)

    def test_decrease_below_zero_reverts(self):
        state = LimiterState.init(BP // 100, 1_000 * ETH, 1_000 * ETH)
        with self.assertRaises(LimitError):
            state.decrease_ether(2_000 * ETH)

    def test_shares_to_burn_limit_shrinks_as_the_limit_fills(self):
        state = LimiterState.init(BP // 100, 1_000 * ETH, 1_000 * ETH)
        before = state.shares_to_burn_limit()
        state.increase_ether(10 * ETH)
        after = state.shares_to_burn_limit()
        self.assertLess(after, before)
        self.assertEqual(after, 0)   # limit reached


class ApplyReportTests(unittest.TestCase):
    def report(self, **over):
        base = dict(
            pre_cl_balance=1_000 * ETH,
            post_cl_balance=1_005 * ETH,
            withdrawal_vault_balance=2 * ETH,
            el_rewards_vault_balance=1 * ETH,
            shares_requested_to_burn=0,
            ether_to_lock_for_withdrawals=0,
            new_shares_to_burn_for_withdrawals=0,
        )
        base.update(over)
        return RebaseReport(**base)

    def test_growth_inside_the_limit_is_counted_in_full(self):
        result = apply_report(self.report(), BP // 100, 1_000 * ETH, 1_000 * ETH)
        self.assertEqual(result.uncounted_cl_growth, 0)
        self.assertEqual(result.uncounted_el_rewards, 0)
        self.assertEqual(result.withdrawals, 2 * ETH)
        self.assertEqual(result.el_rewards, 1 * ETH)

    def test_growth_beyond_the_limit_is_partly_uncounted(self):
        # 1% limit on 1000 ETH = 10 ETH of headroom; CL growth of 5 + withdrawals 2 + EL 1 = 8 fits,
        # so push withdrawals up to see the cap bite
        result = apply_report(
            self.report(withdrawal_vault_balance=9 * ETH), BP // 100, 1_000 * ETH, 1_000 * ETH
        )
        self.assertEqual(result.withdrawals, 5 * ETH)     # 10 - 5 already used by CL growth
        self.assertTrue(result.limit_reached)
        self.assertEqual(result.uncounted_el_rewards, 1 * ETH)

    def test_negative_cl_delta_reduces_pooled_ether(self):
        result = apply_report(
            self.report(post_cl_balance=990 * ETH), BP // 100, 1_000 * ETH, 1_000 * ETH
        )
        self.assertEqual(result.uncounted_cl_growth, 0)


class VaultCheckTests(unittest.TestCase):
    def test_all_consistent_passes(self):
        self.assertIsNone(check_vault_and_burn(10, 10, 5, 5, 3, 3))

    def test_reported_withdrawals_above_actual_reverts(self):
        self.assertIn("IncorrectWithdrawalsVaultBalance", check_vault_and_burn(10, 11, 5, 5, 3, 3))

    def test_reported_el_rewards_above_actual_reverts(self):
        self.assertIn("IncorrectELRewardsVaultBalance", check_vault_and_burn(10, 10, 5, 6, 3, 3))

    def test_reported_shares_above_actual_reverts(self):
        self.assertIn("IncorrectSharesRequestedToBurn", check_vault_and_burn(10, 10, 5, 5, 3, 4))

    def test_reported_below_actual_is_allowed(self):
        self.assertIsNone(check_vault_and_burn(10, 9, 5, 4, 3, 2))


if __name__ == "__main__":
    unittest.main()
