"""Paid live semantic smoke test, using synthetic notes only."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from rexs.interpret import interpret
from rexs.jev import JevProvider, ProviderError

text='Looking for a studio or one bedroom. Budget is around $2,000 with flexibility to go higher. Shared laundry in the building works for me. A gym would be nice but is not required.'
try:
    c=interpret(text,JevProvider())
    checks={
        'target_is_2000':c.budget.target.value==2000,
        'no_invented_hard_ceiling':c.budget.maximum.value is None,
        'budget_is_flexible':c.budget.flexibility=='flexible',
        'studio_and_one_bedroom':{u.bedrooms for u in c.unit_options}=={0,1},
        'shared_laundry_accepted':c.laundry=='shared_acceptable',
    }
    import json
    print(json.dumps({'model':c.model,'usage':c.usage,'checks':checks},indent=2))
    sys.exit(0 if all(checks.values()) else 1)
except ProviderError as e:
    print(e.message,file=sys.stderr)
    sys.exit(2)
