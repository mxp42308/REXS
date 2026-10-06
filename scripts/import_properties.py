"""Rebuild the property registry from the preserved original workbook."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rexs.registry import REGISTRY_PATH, import_workbook, write_registry

root=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('source',nargs='?',default=root/'data/source/Personal Vault Chicagoland.xlsx',type=Path)
p.add_argument('--out',type=Path,default=REGISTRY_PATH)
args=p.parse_args()
try:
    registry=import_workbook(args.source)
    if args.out.resolve()==args.source.resolve(): raise ValueError('Output must not overwrite the source workbook.')
    write_registry(registry,args.out)
    print(json.dumps({'registry':str(args.out),'report':registry['report']},indent=2))
except (OSError,ValueError,KeyError) as e:
    print(str(e),file=sys.stderr)
    sys.exit(1)
