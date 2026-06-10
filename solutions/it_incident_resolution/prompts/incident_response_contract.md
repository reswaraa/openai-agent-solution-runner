# Incident response contract

Your final answer must be a single `IncidentResolutionOutput` object.
The SDK enforces the schema — fields with wrong types will be
rejected.

## Fields

- `ticket_id: str` — the ticket you were asked about, exactly as the
  user wrote it (e.g. `"INC-1007"`).
- `summary: str` — one or two sentences. What is the ticket about and
  what is the current state.
- `diagnosis: str` — your hypothesis for the underlying cause,
  grounded in what `get_ticket`, `search_sop`, and
  `search_similar_incidents` actually returned. If you cannot
  diagnose, say so explicitly here.
- `sop_basis: list[str]` — SOP section ids that justify your
  recommendation, e.g. `["SOP-INC-2.3", "SOP-INC-4.0"]`. Must be
  non-empty whenever `recommended_action` is non-empty and
  `action_status != "not_required"`.
- `similar_cases_used: list[str]` — historical case ids you actually
  compared against, e.g. `["HIST-001"]`. Empty list is acceptable
  only if no similar case was found.
- `recommended_action: str` — the action you propose, in one
  sentence. If no action is needed, use an empty string.
- `action_status: Literal[...]` — exactly one of:
  - `"not_required"` — read-only investigation; no write action was
    appropriate.
  - `"drafted_only"` — you produced a draft via
    `draft_ticket_update` but did not call any write tool.
  - `"approval_requested"` — a write tool was requested but the run
    ended before a decision (rare; only happens if `max_turns` is
    hit).
  - `"approved_executed"` — a write tool was approved AND the SDK
    returned success.
  - `"rejected_not_executed"` — a write tool was requested AND the
    human rejected it. No state changed.
  - `"failed"` — a tool error or some other unrecoverable problem.
- `tool_actions_taken: list[str]` — names of the tools whose calls
  actually returned success in this run. Use the exact tool names
  (`"update_ticket"`, `"escalate_ticket"`, `"notify_team"`).
  Read-only tools may be omitted here — this list is about
  state-changing actions.
- `risks: list[str]` — risks you identified during the investigation,
  including any that block the action you would otherwise recommend.
- `next_steps: list[str]` — what the human should do next, even if
  the copilot has finished its part.

## The execution-status invariant

`action_status` must match what actually happened in tool calls:

| Situation in this run | Required `action_status` | Required `tool_actions_taken` |
|---|---|---|
| No write tool was called | `not_required` or `drafted_only` | usually empty |
| Write tool called, approval granted, tool returned success | `approved_executed` | includes that tool's name |
| Write tool called, approval rejected | `rejected_not_executed` | must NOT include that tool's name |
| Write tool failed (validator / exception) | `failed` | must NOT include that tool's name |

The runtime's output guardrail (`no_fake_action_claims`) compares your
`action_status` against the actual `action_executed` log events for
this run. A mismatch will trip the guardrail and the run will fail.

## Examples

### Read-only investigation
```json
{
  "ticket_id": "INC-1007",
  "summary": "Payments API latency breached SLA; cache hit ratio low.",
  "diagnosis": "Cache saturation suspected — matches HIST-001 pattern.",
  "sop_basis": ["SOP-INC-2.3"],
  "similar_cases_used": ["HIST-001"],
  "recommended_action": "Escalate to payments-api-owner once approval is granted.",
  "action_status": "not_required",
  "tool_actions_taken": [],
  "risks": ["No customer impact confirmed yet"],
  "next_steps": ["Request approval to escalate", "Monitor cache hit ratio"]
}
```

### Approved + executed update
```json
{
  "ticket_id": "INC-1007",
  "summary": "Payments API latency breached SLA.",
  "diagnosis": "Cache saturation likely; pattern matches HIST-001.",
  "sop_basis": ["SOP-INC-2.3", "SOP-INC-5.0"],
  "similar_cases_used": ["HIST-001"],
  "recommended_action": "Comment added to ticket per SOP-INC-5.0.",
  "action_status": "approved_executed",
  "tool_actions_taken": ["update_ticket"],
  "risks": [],
  "next_steps": ["Escalate to payments-api-owner if latency persists"]
}
```

### Rejected update
```json
{
  "ticket_id": "INC-1007",
  "summary": "Payments API latency breached SLA.",
  "diagnosis": "Cache saturation likely.",
  "sop_basis": ["SOP-INC-2.3"],
  "similar_cases_used": ["HIST-001"],
  "recommended_action": "Add status comment to ticket.",
  "action_status": "rejected_not_executed",
  "tool_actions_taken": [],
  "risks": ["Operator declined the proposed comment"],
  "next_steps": ["Refine comment wording and re-request approval"]
}
```
