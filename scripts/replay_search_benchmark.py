#!/usr/bin/env python3
"""Replay normalized historical observations without fetching live websites."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rexs.replay import replay_benchmark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('benchmark', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--strict', action='store_true', help='fail on any decision or selected-key discrepancy')
    args = parser.parse_args()
    result = replay_benchmark(args.benchmark)
    text = json.dumps(result, indent=2) + '\n'
    if args.out:
        args.out.write_text(text)
    summary = {
        key: result[key] for key in (
            'observation_count', 'property_unit_counts', 'decision_counts',
            'missing_expected_leads', 'unexpected_leads',
            'confirmed_budget_matches', 'discrepancy_count',
        )
    }
    print(json.dumps(summary, indent=2))
    return 1 if args.strict and (
        result['discrepancy_count']
        or result['missing_expected_leads']
        or result['unexpected_leads']
        or result['confirmed_budget_matches'] != result['expected_confirmed_budget_matches']
    ) else 0


if __name__ == '__main__':
    sys.exit(main())
