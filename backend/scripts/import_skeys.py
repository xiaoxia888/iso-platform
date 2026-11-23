"""Refresh the offline snapshot: python scripts/import_skeys.py SOURCE.lua."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.services.skey_extraction import extract_catalogue

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('source', type=Path)
parser.add_argument('--output', type=Path, default=Path(__file__).parents[1]/'app/data/ep3d_skeys.json')
if __name__ == '__main__':
    args = parser.parse_args()
    data = extract_catalogue(args.source.read_bytes(), args.source.name)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f"Imported {len(data['entries'])} definitions; SHA256 {data['source_sha256']}")
