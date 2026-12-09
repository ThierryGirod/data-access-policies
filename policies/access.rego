# Company guardrails for data access agreements (OPA / Rego v1).
#
# Input, prepared by render/render.py for every agreement:
#   input.agreement  – the ODRL Agreement written by the OpenMetadata bridge
#   input.roles      – ODCS roles this agreement would receive (flattened customProperties)
#   input.product    – the ODPS data product it targets (null if unknown)
#   input.environment, input.env – the target environment and its entry in config/environments.yaml
#
# The owner approves the business purpose in OpenMetadata; these rules enforce company policy
# before anything is applied. A violated rule keeps the agreement out of the rendered grants and
# is reported back on the OpenMetadata task.
package access.guardrails

import rego.v1

agreement := input.agreement

env_cfg := object.get(input, "env", {})

# Environment settings override company defaults (e.g. shorter limits and test domains in int).
allowed_domains := object.get(env_cfg, "allowedDomains", data.company.allowed_domains)

max_days := object.get(env_cfg, "maxDurationDays", data.company.max_duration_days)

# Masked = read with an 'anonymize' duty; FullAccess = read without it.
access_type := "Masked" if {
	some p in agreement.permission
	some d in p.duty
	d.action == "anonymize"
} else := "FullAccess"

assignee := lower(trim_prefix(agreement.assignee, "mailto:"))

assigner := lower(trim_prefix(agreement.assigner, "mailto:"))

expiries contains c.rightOperand["@value"] if {
	some p in agreement.permission
	some c in p.constraint
	c.leftOperand == "dateTime"
	c.operator == "lt"
}

expiry := min(expiries) if count(expiries) > 0

duration_days := ceil((time.parse_rfc3339_ns(expiry) - time.parse_rfc3339_ns(agreement["dpa:approvedAt"])) / 86400000000000)

deny contains "Not an ODRL Agreement" if agreement["@type"] != "Agreement"

deny contains "Unknown data product: no ODPS descriptor in the policy repository" if input.product == null

deny contains msg if {
	some p in agreement.permission
	not p.action in data.company.allowed_actions
	msg := sprintf("Only %v access is allowed on output ports (requested %q)", [data.company.allowed_actions, p.action])
}

deny contains "Requester and approver must be different people" if assignee == assigner

deny contains msg if {
	not domain_allowed
	msg := sprintf("%s is not an identity of an allowed domain %v", [assignee, allowed_domains])
}

domain_allowed if {
	some d in allowed_domains
	endswith(assignee, concat("", ["@", d]))
}

deny contains "Every agreement needs an end date (constraint dateTime lt …)" if not expiry

deny contains msg if {
	limit := max_days[access_type]
	duration_days > limit
	msg := sprintf("%s access is limited to %d days in %s (requested %d)", [access_type, limit, input.environment, duration_days])
}

deny contains msg if {
	env_cfg.accessRequests == false
	msg := sprintf("Access requests are disabled in %s", [input.environment])
}

deny contains msg if {
	object.get(agreement, "dpa:environment", "") != input.environment
	msg := sprintf("Agreement was approved for %q but is filed under %q", [object.get(agreement, "dpa:environment", ""), input.environment])
}

deny contains msg if {
	some r in input.roles
	duration_days > r.maxDurationDays
	msg := sprintf("Role %s (contract %s) allows at most %d days (requested %d)", [r.role, r.contract, r.maxDurationDays, duration_days])
}

deny contains msg if {
	some r in input.roles
	r.requiresTicket == true
	not agreement["dpa:ticketId"]
	msg := sprintf("Role %s (contract %s) requires a ticket id, e.g. the DPO approval", [r.role, r.contract])
}

deny contains msg if {
	count(object.get(agreement, "dpa:reason", "")) < data.company.min_reason_length
	msg := sprintf("A business reason of at least %d characters is required", [data.company.min_reason_length])
}

deny contains "The agreement matches no role of any output port contract" if {
	input.product != null
	count(input.roles) == 0
}
