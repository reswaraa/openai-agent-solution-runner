# Service catalog (mock)

Fake service catalog. Used by the IT incident copilot prototype.

## payments-api

- owner_group: payments-api-owner
- escalation_group: payments-api-owner
- criticality: P1
- common_failure_modes:
  - cache saturation
  - upstream auth latency
  - database connection pool exhaustion

## user-auth-service

- owner_group: auth-platform
- escalation_group: platform-oncall
- criticality: P1
- common_failure_modes:
  - token signing key rotation lag
  - rate-limit misconfiguration
  - downstream LDAP outage

## notification-service

- owner_group: messaging-team
- escalation_group: platform-oncall
- criticality: P2
- common_failure_modes:
  - SMTP queue backlog
  - third-party provider degradation
  - templating service errors

## data-platform

- owner_group: data-platform-team
- escalation_group: incident-manager
- criticality: P2
- common_failure_modes:
  - batch pipeline lag
  - object store throttling
  - warehouse compute saturation
