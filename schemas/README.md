# Schemas

| File | Standard | Source / licence |
|---|---|---|
| `odps-json-schema-v1.1.0.json` | Open Data Product Standard v1.1.0 (Bitol, LF AI & Data) | github.com/bitol-io/open-data-product-standard – Apache 2.0 |
| `odcs-json-schema-v3.2.0.json` | Open Data Contract Standard v3.2.0 (Bitol, LF AI & Data) | github.com/bitol-io/open-data-contract-standard – Apache 2.0 |
| `dpa-odrl-agreement.schema.json` | This repo's ODRL 2.2 profile for data product access agreements | own |

## ODRL profile `urn:dpa:profile:v1`

An approved OpenMetadata Data Access Request becomes one W3C ODRL 2.2 `Agreement`:

| ODRL | Meaning |
|---|---|
| `uid` | `urn:openmetadata:task:<task id>` |
| `assigner` / `assignee` | approver / requester (`mailto:`) |
| `permission.target` | `urn:dataproduct:<ODPS id>` |
| `permission.action` | `read` (guardrails allow nothing else on output ports) |
| `permission.constraint` | `dateTime lt <end date>` – required |
| `permission.duty: anonymize` | present = **Masked** access, absent = **FullAccess** |
| `permission.dpa:outputPort` | optional: limit the agreement to one ODPS output port |
| `dpa:environment` | the environment it was approved in (`int`, `prod`); must match its folder |
| `dpa:*` | provenance: OpenMetadata task, ticket, reason, approval time |
