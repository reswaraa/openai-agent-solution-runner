# IT Incident SOP (mock)

This document is a fake SOP used by the OpenAI Agents SDK Solution Runner
prototype. It is intentionally generic and does not reflect any real
internal process.

## SOP-INC-1.0 Severity levels

- P1 — customer-facing outage or data loss. Immediate response required.
- P2 — major degradation, SLA breach, or partial outage. Response within
  15 minutes.
- P3 — minor degradation, single non-critical service. Response within
  business hours.

## SOP-INC-2.0 Required initial investigation steps

Every incident must capture, in this order:

1. Read the ticket with `get_ticket` and record the severity, service,
   reported symptoms, and any prior comments.
2. Identify the impacted service from the service catalog with
   `search_service_catalog`.
3. Search the historical incident database with
   `search_similar_incidents` for at least two prior cases that share
   the same service or symptom.
4. Cross-reference the SOP with `search_sop` to find the relevant
   procedure for the symptom pattern.

## SOP-INC-2.3 Cache saturation pattern

Symptoms: cache hit ratio drop below 70 percent, p95 latency rising on
read-heavy endpoints. Mitigation: page the owning team, clear cache
pressure (do not bypass approval), monitor recovery.

## SOP-INC-3.0 SLA breach handling

When latency, error rate, or availability breach the documented SLA for
the impacted service:

1. Confirm the breach is sustained (more than two consecutive samples).
2. Escalate to the service owner via `escalate_ticket`. Escalation
   requires human approval.
3. Update the ticket with the breach evidence and ETA via
   `update_ticket` once approved.

## SOP-INC-4.0 Escalation rules

- Cache, latency, or saturation on `payments-api` escalates to
  `payments-api-owner`.
- Platform-wide degradation escalates to `platform-oncall`.
- Anything that requires a leadership decision escalates to
  `incident-manager`.
- Notifications outside the ticket (Slack, email) require approval and
  must include the ticket id.

## SOP-INC-4.1 Approval requirements

- Read-only and draft-only tools never require approval.
- `update_ticket`, `escalate_ticket`, `notify_team` always require
  human approval.
- Approval requests must include the proposed payload exactly as it
  will be sent.

## SOP-INC-5.0 Ticket update standards

- Lead with the action ("Escalating to payments-api-owner").
- Include the SLA breach details if applicable.
- Reference SOP sections by id when a procedure is being followed.
- Avoid speculative root cause; state observed symptoms.

## SOP-INC-5.1 Example wording

> Escalating INC-1007 to payments-api-owner per SOP-INC-4.0. p95 latency
> has been above 2s for 15 minutes and the cache hit ratio is below 70
> percent. Following SOP-INC-2.3 (cache saturation pattern).
