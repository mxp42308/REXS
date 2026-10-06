"""Open registry websites and write audited unit decisions and review leads."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rexs.registry import load_registry
from rexs.search import search_inventory

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('criteria', type=Path, help='Search-criteria JSON from the brief.')
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--limit', type=int, default=None, help='How many neighborhood websites to open. Omit it to open all of them.')
parser.add_argument('--offset', type=int, default=0)
parser.add_argument('--mode', choices=('INTERNAL_REVIEW', 'CLIENT_READY'), default='INTERNAL_REVIEW')
args = parser.parse_args()
if args.limit is not None and not 1 <= args.limit <= 2000:
    parser.error('--limit must be between 1 and 2000.')
result = search_inventory(
    json.loads(args.criteria.read_text()), load_registry(),
    limit=args.limit, offset=args.offset, mode=args.mode,
)
args.out.write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps({
    'selected': result['eligible_count'],
    'decision_counts': result['decision_counts'],
    'searched': result['sites_searched'],
    'remaining': result['sites_remaining'],
    'out': str(args.out),
}))
