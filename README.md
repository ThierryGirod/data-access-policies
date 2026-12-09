# Data access policies (policy as code)

This repository is the **single source of truth for who may access which data product, and until when**.
Nobody grants access by hand: an approved request in OpenMetadata becomes a file here, and the
pipeline enforces it.

```
product/                                    Databricks Asset Bundle (targets dev / int / prod)
products/<product>/product.odps.yaml        Data product + output ports          Open Data Product Standard v1.1 (Bitol / LF)
products/<product>/contracts/*.odcs.yaml    Contracts, roles, approvers,         Open Data Contract Standard v3.2 (Bitol / LF)
                                            one server per environment
agreements/<env>/<product>/<task>.odrl.json One approved request each            W3C ODRL 2.2 Agreement (profile in schemas/)
config/environments.yaml                    dev / int / prod settings
policies/*.rego, policies/data.json         Company guardrails + unit tests       Open Policy Agent (CNCF graduated)
render/                                     ODRL + ODPS + ODCS → OpenTofu, per environment
infra/databricks/, infra/apim/              OpenTofu roots, state per environment OpenTofu + Databricks / azurerm providers
status/<env>/applied.json                   What that environment's last apply enforced (read by its bridge)
.github/workflows/release.yml               product: dev → int → approval → prod
.github/workflows/access.yml                agreements: int and prod, on push and hourly
```

## Lifecycle of an agreement

1. A consumer requests access in OpenMetadata and the data owner approves.
2. The bridge of that environment writes `agreements/<env>/<product>/<task-id>.odrl.json`, as a commit or a pull request.
3. The pipeline validates every file against its standard and runs the OPA guardrails. Agreements
   that violate a rule are left out and reported (`status/<env>/applied.json → denied`).
4. `render/render.py --env <env>` maps each agreement to ODCS roles of the product's output ports, takes the
   contract servers of that environment and writes `infra/*/*.auto.tf.json` (a copy goes to `status/<env>/`).
   One `databricks_grant` per (principal, securable), privileges merged.
5. `tofu apply` enforces the result. Grants that are no longer backed by an agreement are removed.
6. `status/<env>/applied.json` is committed. The bridge marks the request **Granted**, **Revoked** (policy
   violation) or **Expired** in OpenMetadata.
7. Revoke = the owner clicks Revoke → the bridge deletes the agreement file → the next apply removes access.
   End dates are enforced by the hourly scheduled run.

## Run locally

```bash
pip install pyyaml jsonschema          # + opa and tofu on PATH
export DATABRICKS_HOST=… DATABRICKS_CLIENT_ID=… DATABRICKS_CLIENT_SECRET=…
scripts/pipeline.sh prod plan          # or: scripts/pipeline.sh int apply
```

## Adding a publication channel

Add an output port to the ODPS file, a contract with a `servers` entry of the new type and roles
with `grantedForAccessTypes`, then teach `render/render.py` that server type (for example Kafka ACLs or
storage RBAC) and add an `infra/<target>/` root. Agreements, guardrails and the OpenMetadata flow stay the same.

## Guardrails (policies/access.rego)

* Only `read` on output ports.
* Requester ≠ approver; requester must be an identity of an allowed domain.
* Every agreement has an end date. Masked ≤ 365 days, FullAccess ≤ 90 days (`policies/data.json`);
  an environment can set stricter limits and other allowed domains (`config/environments.yaml`, e.g. int).
* Access requests are refused in environments with `accessRequests: false` (dev).
* An agreement must be filed under the environment it was approved in (`dpa:environment`).
* Role limits from the ODCS contract (`maxDurationDays`, `requiresTicket`), e.g. the PII port needs a DPO ticket.
* A business reason of at least 20 characters.

`opa test policies` runs the unit tests (also in CI).
