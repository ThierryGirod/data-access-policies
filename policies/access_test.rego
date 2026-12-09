package access.guardrails_test

import data.access.guardrails
import rego.v1

base := {
	"@type": "Agreement",
	"uid": "urn:openmetadata:task:t1",
	"assigner": "mailto:anna.steward@yourcompany.ch",
	"assignee": "mailto:marco.analyst@yourcompany.ch",
	"dpa:approvedAt": "2026-12-05T10:00:00Z",
	"dpa:reason": "Q1 churn analysis aggregated per canton",
	"dpa:environment": "prod",
	"permission": [{
		"target": "urn:dataproduct:5e2cb015",
		"action": "read",
		"constraint": [{"leftOperand": "dateTime", "operator": "lt", "rightOperand": {"@value": "2027-01-04T10:00:00Z", "@type": "xsd:dateTime"}}],
		"duty": [{"action": "anonymize"}],
	}],
}

reader := {"role": "customer_address_link_reader", "contract": "customer_address_link"}

pii_reader := {"role": "customer_address_link_pii_reader", "contract": "customer_address_link_full", "maxDurationDays": 90, "requiresTicket": true}

prod_env := {"accessRequests": true}

int_env := {"accessRequests": true, "allowedDomains": ["yourcompany.ch", "test.yourcompany.ch"], "maxDurationDays": {"Masked": 30, "FullAccess": 7}}

inp(a, roles) := {"agreement": a, "roles": roles, "product": {"name": "Swiss Address Master"}, "environment": "prod", "env": prod_env}

inp_env(a, roles, name, env) := {"agreement": a, "roles": roles, "product": {"name": "Swiss Address Master"}, "environment": name, "env": env}

full(a) := json.patch(a, [{"op": "remove", "path": "/permission/0/duty"}])

expires(a, ts) := json.patch(a, [{"op": "replace", "path": "/permission/0/constraint/0/rightOperand/@value", "value": ts}])

test_masked_30_days_allowed if {
	count(guardrails.deny) == 0 with input as inp(base, [reader])
	guardrails.access_type == "Masked" with input as inp(base, [reader])
}

test_full_without_ticket_denied if {
	some msg in guardrails.deny with input as inp(full(base), [reader, pii_reader])
	contains(msg, "requires a ticket id")
}

test_full_with_ticket_allowed if {
	a := json.patch(full(base), [{"op": "add", "path": "/dpa:ticketId", "value": "DPO-77"}])
	count(guardrails.deny) == 0 with input as inp(a, [reader, pii_reader])
	guardrails.access_type == "FullAccess" with input as inp(a, [reader, pii_reader])
}

test_full_longer_than_90_days_denied if {
	a := json.patch(expires(full(base), "2027-06-01T10:00:00Z"), [{"op": "add", "path": "/dpa:ticketId", "value": "DPO-77"}])
	some msg in guardrails.deny with input as inp(a, [reader, pii_reader])
	contains(msg, "limited to 90 days")
}

test_masked_longer_than_a_year_denied if {
	some msg in guardrails.deny with input as inp(expires(base, "2028-06-01T10:00:00Z"), [reader])
	contains(msg, "limited to 365 days")
}

test_self_approval_denied if {
	a := json.patch(base, [{"op": "replace", "path": "/assigner", "value": "mailto:Marco.Analyst@yourcompany.ch"}])
	"Requester and approver must be different people" in guardrails.deny with input as inp(a, [reader])
}

test_foreign_domain_denied if {
	a := json.patch(base, [{"op": "replace", "path": "/assignee", "value": "mailto:someone@gmail.com"}])
	some msg in guardrails.deny with input as inp(a, [reader])
	contains(msg, "not an identity of an allowed domain")
}

test_write_denied if {
	a := json.patch(base, [{"op": "replace", "path": "/permission/0/action", "value": "modify"}])
	some msg in guardrails.deny with input as inp(a, [reader])
	contains(msg, "access is allowed on output ports")
}

test_missing_end_date_denied if {
	a := json.patch(base, [{"op": "remove", "path": "/permission/0/constraint"}])
	"Every agreement needs an end date (constraint dateTime lt …)" in guardrails.deny with input as inp(a, [reader])
}

test_short_reason_denied if {
	a := json.patch(base, [{"op": "replace", "path": "/dpa:reason", "value": "need it"}])
	some msg in guardrails.deny with input as inp(a, [reader])
	contains(msg, "business reason")
}

test_unknown_product_denied if {
	some msg in guardrails.deny with input as {"agreement": base, "roles": [], "product": null, "environment": "prod", "env": prod_env}
	contains(msg, "Unknown data product")
}

test_dev_has_no_access_requests if {
	a := json.patch(base, [{"op": "replace", "path": "/dpa:environment", "value": "dev"}])
	"Access requests are disabled in dev" in guardrails.deny with input as inp_env(a, [reader], "dev", {"accessRequests": false})
}

test_prod_agreement_filed_under_int_denied if {
	some msg in guardrails.deny with input as inp_env(base, [reader], "int", int_env)
	contains(msg, "approved for \"prod\" but is filed under \"int\"")
}

test_int_has_shorter_limits if {
	a := json.patch(expires(base, "2027-01-20T10:00:00Z"), [{"op": "replace", "path": "/dpa:environment", "value": "int"}])
	some msg in guardrails.deny with input as inp_env(a, [reader], "int", int_env)
	contains(msg, "Masked access is limited to 30 days in int")
}

test_int_allows_test_domain if {
	a := json.patch(base, [
		{"op": "replace", "path": "/dpa:environment", "value": "int"},
		{"op": "replace", "path": "/assignee", "value": "mailto:persona1@test.yourcompany.ch"},
		{"op": "replace", "path": "/permission/0/constraint/0/rightOperand/@value", "value": "2026-12-20T10:00:00Z"},
	])
	count(guardrails.deny) == 0 with input as inp_env(a, [reader], "int", int_env)
}

test_test_domain_not_allowed_in_prod if {
	a := json.patch(base, [{"op": "replace", "path": "/assignee", "value": "mailto:persona1@test.yourcompany.ch"}])
	some msg in guardrails.deny with input as inp(a, [reader])
	contains(msg, "not an identity of an allowed domain")
}
