"""Audit an accounting-oracle report against Lido's CL balance decrease check.

    python3 -m lido_oracle.cli report.json

Exit code: 0 when the report would be accepted with no unauthenticated pending
balance, 1 when it would revert or when pending balance escapes the second
opinion, 2 when the input file is malformed.
"""

from __future__ import annotations

import argparse
import json
import sys

from .checks import CheckParams, ReportData, SecondOpinion, check_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lido-oracle", description=__doc__)
    parser.add_argument("report", help="path to the report JSON")
    args = parser.parse_args(argv)

    with open(args.report, "r", encoding="utf-8") as fh:
        doc = json.load(fh)

    try:
        params = CheckParams(**doc["params"])
        window = [ReportData(**row) for row in doc["window"]]
        opinion_doc = doc.get("opinion")
        opinion = SecondOpinion(**opinion_doc) if opinion_doc else None
    except (KeyError, TypeError) as exc:
        print(f"malformed report file: {exc}", file=sys.stderr)
        return 2

    outcome = check_report(
        params,
        window,
        opinion=opinion,
        cl_withdrawals=int(doc.get("cl_withdrawals", 0)),
        window_seconds=int(doc.get("window_seconds", 36 * 24 * 60 * 60)),
    )
    print(
        json.dumps(
            {
                "reverted": outcome.reverted,
                "reason": outcome.reason,
                "actual_diff": outcome.actual_diff,
                "max_allowed_diff": outcome.max_allowed_diff,
                "second_opinion_asked": outcome.second_opinion_asked,
                "pending_unauthenticated": outcome.pending_unauthenticated,
                "notes": outcome.notes,
                "summary": outcome.summary(),
            },
            indent=2,
        )
    )
    return 1 if (outcome.reverted or outcome.pending_unauthenticated) else 0


if __name__ == "__main__":
    raise SystemExit(main())
