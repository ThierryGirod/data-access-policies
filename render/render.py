"""Render approved ODRL agreements into OpenTofu code, after checking them against the OPA guardrails.

    products/<product>/product.odps.yaml          ODPS data product, output ports → contractId
    products/<product>/contracts/*.odcs.yaml       ODCS contracts: servers, schema objects, roles
    agreements/<env>/<product>/*.odrl.json         ODRL agreements written by the bridge of that environment
    config/environments.yaml                       dev / int / prod settings
    policies/*.rego + policies/data.json           OPA guardrails
          │
          ▼
    infra/databricks/grants.auto.tf.json           databricks_grant per (principal, securable) – working file for this run
    infra/apim/subscriptions.auto.tf.json          azurerm_api_management_subscription per (principal, API)
    status/<env>/render.json                       what will be active / denied / expired after the next apply
    status/<env>/*.auto.tf.json                    copy of the generated code, committed for audit

Each contract lists one server per environment; only the servers of --env are rendered.

Usage:
    python render/render.py --env prod                 # render + guardrails (pipeline step 3)
    python render/render.py --env prod --mark-applied  # after a successful `tofu apply`
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PRIVILEGE_DEFAULTS = {"read": ["SELECT"], "write": ["SELECT", "MODIFY"]}


# --------------------------------------------------------------------------- loading
def custom_props(obj: dict) -> dict:
    return {p["property"]: p.get("value") for p in obj.get("customProperties") or []}


def load_products(root: Path) -> dict[str, dict]:
    """ODPS id → {'odps': …, 'contracts': {contractId: odcs}}"""
    products = {}
    for odps_file in sorted(root.glob("products/*/product.odps.yaml")):
        odps = yaml.safe_load(odps_file.read_text())
        contracts = {}
        for c in sorted(odps_file.parent.glob("contracts/*.odcs.yaml")):
            odcs = yaml.safe_load(c.read_text())
            contracts[odcs["id"]] = odcs
        products[odps["id"]] = {"odps": odps, "contracts": contracts, "folder": odps_file.parent.name}
    return products


def load_agreements(root: Path, env: str) -> list[tuple[Path, dict]]:
    return [(p, json.loads(p.read_text())) for p in sorted(root.glob(f"agreements/{env}/**/*.odrl.json"))]


def load_environments(root: Path) -> dict:
    return yaml.safe_load((root / "config" / "environments.yaml").read_text())["environments"]


def load_principal_map(root: Path, env: str) -> dict:
    f = root / "config" / "principals.yaml"
    if not f.exists():
        return {}
    return ((yaml.safe_load(f.read_text()) or {}).get("principals") or {}).get(env) or {}


# --------------------------------------------------------------------------- agreement helpers
def access_type(agreement: dict) -> str:
    for p in agreement.get("permission", []):
        if any(d.get("action") == "anonymize" for d in p.get("duty", [])):
            return "Masked"
    return "FullAccess"


def expiry(agreement: dict) -> datetime | None:
    values = [
        c["rightOperand"]["@value"] if isinstance(c.get("rightOperand"), dict) else c.get("rightOperand")
        for p in agreement.get("permission", [])
        for c in p.get("constraint", [])
        if c.get("leftOperand") == "dateTime" and c.get("operator") == "lt"
    ]
    return min(datetime.fromisoformat(v.replace("Z", "+00:00")) for v in values) if values else None


def product_for(agreement: dict, products: dict) -> dict | None:
    targets = {p.get("target", "") for p in agreement.get("permission", [])}
    for pid, prod in products.items():
        if f"urn:dataproduct:{pid}" in targets:
            return prod
    return None


def roles_for(agreement: dict, product: dict | None, env: str) -> list[dict]:
    """ODCS roles of the product's output ports that this agreement's access type unlocks in env."""
    if not product:
        return []
    wanted_ports = {p.get("dpa:outputPort") for p in agreement.get("permission", []) if p.get("dpa:outputPort")}
    atype = access_type(agreement)
    roles = []
    for port in product["odps"].get("outputPorts", []):
        if wanted_ports and port["name"] not in wanted_ports:
            continue
        contract = product["contracts"].get(port.get("contractId"))
        if not contract:
            continue
        for role in contract.get("roles") or []:
            props = custom_props(role)
            if atype not in (props.get("grantedForAccessTypes") or []):
                continue
            roles.append({
                "role": role["role"],
                "contract": contract["name"],
                "port": port["name"],
                "privileges": props.get("privileges") or PRIVILEGE_DEFAULTS.get(role.get("access", "read"), ["SELECT"]),
                "maxDurationDays": props.get("maxDurationDays"),
                "requiresTicket": props.get("requiresTicket", False),
                "servers": [s for s in contract.get("servers") or [] if s.get("environment") == env],
                "objects": [o.get("physicalName") or o["name"] for o in contract.get("schema") or []],
            })
    # OPA treats a missing number as "no limit": drop nulls so rules only fire where a limit exists
    return [{k: v for k, v in r.items() if v is not None} for r in roles]


# --------------------------------------------------------------------------- guardrails
def opa_deny(opa: str, policy_dir: Path, opa_input: dict) -> list[str]:
    res = subprocess.run(
        [opa, "eval", "--format", "json", "--stdin-input", "-d", str(policy_dir), "data.access.guardrails.deny"],
        input=json.dumps(opa_input), capture_output=True, text=True, check=True,
    )
    out = json.loads(res.stdout)
    try:
        return sorted(out["result"][0]["expressions"][0]["value"])
    except (KeyError, IndexError):
        return []


# --------------------------------------------------------------------------- tofu generation
def tf_name(*parts: str) -> str:
    raw = "_".join(parts)
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()[:60]
    return f"g_{slug}_{hashlib.sha1(raw.encode()).hexdigest()[:8]}"


def render(root: Path, env: str, now: datetime, opa: str) -> dict:
    envs = load_environments(root)
    if env not in envs:
        sys.exit(f"unknown environment {env!r}; known: {', '.join(envs)}")
    env_cfg = {k: v for k, v in envs[env].items() if v is not None}
    products = load_products(root)
    principal_map = load_principal_map(root, env)
    dbx: dict[tuple[str, str, str], dict] = {}     # (principal, kind, securable) → {privileges, agreements}
    apim: dict[str, dict] = {}
    status = {"environment": env, "renderedAt": now.isoformat(), "active": [], "denied": [], "expired": []}

    for path, ag in load_agreements(root, env):
        uid = ag.get("uid", path.stem)
        task = ag.get("dpa:openmetadataTask")
        exp = expiry(ag)
        if exp and exp <= now:
            status["expired"].append({"uid": uid, "task": task, "file": str(path.relative_to(root)), "expiredAt": exp.isoformat()})
            continue
        product = product_for(ag, products)
        roles = roles_for(ag, product, env)
        deny = opa_deny(opa, root / "policies", {
            "agreement": ag,
            "roles": [{k: v for k, v in r.items() if k not in ("servers", "objects")} for r in roles],
            "product": product["odps"] if product else None,
            "environment": env,
            "env": env_cfg,
        })
        if deny:
            status["denied"].append({"uid": uid, "task": task, "file": str(path.relative_to(root)), "violations": deny})
            continue

        email = ag["assignee"].removeprefix("mailto:")
        principal = principal_map.get(email, email)
        securables = []
        for r in roles:
            for srv in r["servers"]:
                if srv.get("type") == "databricks":
                    cat, sch = srv["catalog"], srv["schema"]
                    for kind, name, privs in (
                        ("catalog", cat, ["USE_CATALOG"]),
                        ("schema", f"{cat}.{sch}", ["USE_SCHEMA"]),
                        *(("table", f"{cat}.{sch}.{obj}", r["privileges"]) for obj in r["objects"]),
                    ):
                        g = dbx.setdefault((principal, kind, name), {"privileges": set(), "agreements": set()})
                        g["privileges"].update(privs)
                        g["agreements"].add(uid)
                        if kind == "table":
                            securables.append(f"databricks:{name}")
                elif srv.get("type") == "api":
                    props = custom_props(srv)
                    key = tf_name("apim", principal, r["contract"])
                    apim.setdefault(key, {
                        "api_management_name": props.get("apimName"),
                        "resource_group_name": props.get("apimResourceGroup"),
                        "product_id": props.get("apimProductId"),
                        "display_name": f"{principal} – {r['contract']}"[:100],
                        "state": "active",
                        "allow_tracing": False,
                        "//": [],
                    })["//"].append(uid)
                    securables.append(f"api:{srv.get('location')}")
        status["active"].append({
            "uid": uid, "task": task, "principal": principal, "accessType": access_type(ag),
            "expires": exp.isoformat() if exp else None, "securables": sorted(set(securables)),
        })

    # databricks_grant is authoritative per (principal, securable): one resource per pair, privileges merged
    grants = {}
    for (principal, kind, name), g in sorted(dbx.items()):
        grants[tf_name(kind, principal, name)] = {
            "//": "from agreements: " + ", ".join(sorted(g["agreements"])),
            kind: name,
            "principal": principal,
            "privileges": sorted(g["privileges"]),
        }
    dbx_code = {"resource": {"databricks_grant": grants}} if grants else {"//": f"no active agreements in {env}"}
    for v in apim.values():
        v["//"] = "from agreements: " + ", ".join(sorted(v["//"]))
    apim_code = ({"resource": {"azurerm_api_management_subscription": apim}} if apim
                 else {"//": f"no active agreements in {env}"})
    write_json(root / "infra/databricks/grants.auto.tf.json", dbx_code)      # working file, gitignored
    write_json(root / "infra/apim/subscriptions.auto.tf.json", apim_code)
    write_json(root / f"status/{env}/grants.auto.tf.json", dbx_code)          # committed copy for audit
    write_json(root / f"status/{env}/subscriptions.auto.tf.json", apim_code)
    write_json(root / f"status/{env}/render.json", status)
    return status


def mark_applied(root: Path, env: str) -> dict:
    """Record what the last successful apply enforced in env; that environment's bridge reads this file."""
    status = json.loads((root / f"status/{env}/render.json").read_text())
    commit = os.getenv("GITHUB_SHA") or subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    applied = {**status, "appliedAt": datetime.now(timezone.utc).isoformat(), "commit": commit,
               "runUrl": os.getenv("RUN_URL")}
    write_json(root / f"status/{env}/applied.json", applied)
    return applied


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--env", required=True, help="dev, int or prod (config/environments.yaml)")
    ap.add_argument("--mark-applied", action="store_true")
    ap.add_argument("--now", help="override the current time (ISO 8601) for tests")
    args = ap.parse_args()
    root = Path(args.root)
    if args.mark_applied:
        s = mark_applied(root, args.env)
        print(f"[{args.env}] applied: {len(s['active'])} active, {len(s['expired'])} expired, {len(s['denied'])} denied")
        return
    opa = os.getenv("OPA_BIN") or shutil.which("opa")
    if not opa:
        sys.exit("opa binary not found (set OPA_BIN)")
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else datetime.now(timezone.utc)
    s = render(root, args.env, now, opa)
    print(f"[{args.env}] rendered: {len(s['active'])} active, {len(s['expired'])} expired, {len(s['denied'])} denied")
    for d in s["denied"]:
        print(f"  DENIED {d['uid']}: " + "; ".join(d["violations"]))


if __name__ == "__main__":
    main()
