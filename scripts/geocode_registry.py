#!/usr/bin/env python3
"""Batch-geocode property registry addresses (Nominatim 1 req/s). Idempotent."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rexs.geocode_registry import enrich_registry_coords


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--limit', type=int, default=None, help='Max properties to geocode this run')
    args = p.parse_args()
    report = enrich_registry_coords(limit=args.limit)
    print(report)


if __name__ == '__main__':
    main()
