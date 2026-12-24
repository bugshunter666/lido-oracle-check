import unittest

from lido_oracle.checks import (
    CheckParams,
    ReportData,
    SecondOpinion,
    calc_window_diff,
    check_report,
    find_window_baseline_index,
)

DAY = 24 * 60 * 60
WINDOW = 36 * DAY
ETH = 10**18


def params(**over):
    base = dict(
        pre_cl_balance=1_000 * ETH,
        post_cl_balance=900 * ETH,
        post_cl_validators_balance=900 * ETH,
        deposits=0,
        time_elapsed=DAY,
        max_cl_balance_decrease_bp=100,      # 1%
        withdrawal_vault_balance=10 * ETH,
        cl_balance_oracles_error_upper_bp_limit=50,
    )
    base.update(over)
    return CheckParams(**base)


def window(baseline_balance: int, ts: int = 0, cl_balance: int = None, deposits: int = 0, withdrawals: int = 0):
    """Two snapshots: the baseline and this report's own snapshot (the contract stores it first)."""
    return [
        ReportData(timestamp=ts, cl_balance=baseline_balance, deposits=0, cl_withdrawals=0),
        ReportData(
            timestamp=ts + DAY,
            cl_balance=cl_balance if cl_balance is not None else 900 * ETH,
            deposits=deposits,
            cl_withdrawals=withdrawals,
        ),
    ]


class WindowMathTests(unittest.TestCase):
    def test_single_report_has_no_diff(self):
        # the only snapshot is this report's own (the contract stores it before checking),
        # so the expected balance equals the reported one and the diff is zero
        data = [ReportData(timestamp=0, cl_balance=900 * ETH, deposits=0, cl_withdrawals=0)]
        self.assertEqual(calc_window_diff(100, 900 * ETH, data, WINDOW), (0, 0))

    def test_diff_uses_baseline_plus_deposits_minus_withdrawals(self):
        data = window(1_000 * ETH, deposits=50 * ETH, withdrawals=10 * ETH)
        actual, allowed = calc_window_diff(100, 900 * ETH, data, WINDOW)
        expected = 1_000 * ETH + 50 * ETH - 10 * ETH
        self.assertEqual(actual, expected - 900 * ETH)
        self.assertEqual(allowed, expected * 100 // 10_000)

    def test_no_diff_when_expected_below_reported(self):
        data = window(1_000 * ETH, cl_balance=1_100 * ETH)
        self.assertEqual(calc_window_diff(100, 1_100 * ETH, data, WINDOW), (0, 0))

    def test_baseline_is_the_oldest_snapshot_inside_the_window(self):
        data = [
            ReportData(timestamp=0, cl_balance=500 * ETH, deposits=0, cl_withdrawals=0),
            ReportData(timestamp=100 * DAY, cl_balance=1_000 * ETH, deposits=0, cl_withdrawals=0),
            ReportData(timestamp=101 * DAY, cl_balance=900 * ETH, deposits=0, cl_withdrawals=0),
        ]
        self.assertEqual(find_window_baseline_index(data, WINDOW), 1)


class EarlyReturnTests(unittest.TestCase):
    def test_no_decrease_returns_early(self):
        outcome = check_report(params(pre_cl_balance=900 * ETH, post_cl_balance=950 * ETH), window(900 * ETH))
        self.assertFalse(outcome.reverted)
        self.assertFalse(outcome.second_opinion_asked)

    def test_decrease_covered_by_withdrawals_returns_early(self):
        outcome = check_report(params(), window(1_000 * ETH), cl_withdrawals=200 * ETH)
        self.assertFalse(outcome.reverted)
        self.assertFalse(outcome.second_opinion_asked)


class BreachTests(unittest.TestCase):
    def test_breach_without_second_opinion_reverts(self):
        outcome = check_report(params(), window(1_000 * ETH))
        self.assertTrue(outcome.reverted)
        self.assertIn("IncorrectCLBalanceDecrease", outcome.reason)

    def test_breach_confirmed_by_second_opinion_accepts_and_exposes_the_gap(self):
        """The #1968 scenario: pending balance is lost, the second opinion never sees it."""
        p = params(
            post_cl_balance=900 * ETH,            # validators + pending
            post_cl_validators_balance=900 * ETH, # validators only; pending was zeroed by the report
        )
        opinion = SecondOpinion(
            cl_oracle_balance_gwei=900 * ETH // 10**9,
            oracle_withdrawal_vault_balance=10 * ETH,
        )
        outcome = check_report(p, window(1_000 * ETH), opinion=opinion)
        self.assertFalse(outcome.reverted)
        self.assertTrue(outcome.second_opinion_asked)
        self.assertEqual(outcome.pending_unauthenticated, 0)   # nothing pending left to compare

    def test_pending_inside_reported_balance_is_never_compared(self):
        p = params(
            post_cl_balance=900 * ETH,
            post_cl_validators_balance=850 * ETH,   # 50 ETH of pending inside the 900
        )
        opinion = SecondOpinion(
            cl_oracle_balance_gwei=850 * ETH // 10**9,
            oracle_withdrawal_vault_balance=10 * ETH,
        )
        outcome = check_report(p, window(1_000 * ETH), opinion=opinion)
        self.assertFalse(outcome.reverted)
        self.assertEqual(outcome.pending_unauthenticated, 50 * ETH)

    def test_second_opinion_below_reported_validators_reverts(self):
        opinion = SecondOpinion(cl_oracle_balance_gwei=800 * ETH // 10**9, oracle_withdrawal_vault_balance=10 * ETH)
        outcome = check_report(params(), window(1_000 * ETH), opinion=opinion)
        self.assertTrue(outcome.reverted)
        self.assertIn("NegativeRebaseFailedCLBalanceMismatch", outcome.reason)

    def test_second_opinion_outside_error_limit_reverts(self):
        opinion = SecondOpinion(cl_oracle_balance_gwei=950 * ETH // 10**9, oracle_withdrawal_vault_balance=10 * ETH)
        outcome = check_report(params(), window(1_000 * ETH), opinion=opinion)
        self.assertTrue(outcome.reverted)
        self.assertIn("NegativeRebaseFailedCLBalanceMismatch", outcome.reason)

    def test_withdrawal_vault_mismatch_reverts(self):
        opinion = SecondOpinion(cl_oracle_balance_gwei=900 * ETH // 10**9, oracle_withdrawal_vault_balance=11 * ETH)
        outcome = check_report(params(), window(1_000 * ETH), opinion=opinion)
        self.assertTrue(outcome.reverted)
        self.assertIn("WithdrawalVaultBalanceMismatch", outcome.reason)


if __name__ == "__main__":
    unittest.main()
