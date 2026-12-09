"""Validate every ODPS product, ODCS contract and ODRL agreement against its JSON schema."""
import json
import sys
from pathlib import Path

import yaml
from jsonschema import validators

ROOT = Path(__file__).resolve().parent.parent
CHECKS = [
    ("schemas/odps-json-schema-v1.1.0.json", "products/*/product.odps.yaml"),
    ("schemas/odcs-json-schema-v3.2.0.json", "products/*/contracts/*.odcs.yaml"),
    ("schemas/dpa-odrl-agreement.schema.json", "agreements/**/*.odrl.json"),
]

failed = 0
for schema_file, pattern in CHECKS:
    schema = json.loads((ROOT / schema_file).read_text())
    validator = validators.validator_for(schema)(schema)
    for f in sorted(ROOT.glob(pattern)):
        doc = json.loads(f.read_text()) if f.suffix == ".json" else yaml.safe_load(f.read_text())
        errors = list(validator.iter_errors(doc))
        print(f"{'OK  ' if not errors else 'FAIL'} {f.relative_to(ROOT)}")
        for e in errors[:5]:
            print(f"       {e.json_path}: {e.message[:200]}")
        failed += bool(errors)
sys.exit(1 if failed else 0)
