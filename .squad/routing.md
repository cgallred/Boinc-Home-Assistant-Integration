# Work Routing

How to decide who handles what.

## Routing Table

| Work Type | Route To | Examples |
|-----------|----------|----------|
| Home Assistant integration | Integration | Add sensors or actions, update the coordinator, document the feature |
| BOINC GUI RPC and bundled pyboinc | PyBOINC | Identify available reply fields, verify protocol behavior, add or correct a library method |
| Tests and verification | Tester | Cover sensor values, missing data, and RPC failures |
| Scope, design, and code review | Lead | Decide which layer owns a change, split larger requests, review a proposed implementation |

## Issue Routing

| Label | Action | Who |
|-------|--------|-----|
| `squad` | Triage: analyze issue, assign `squad:{member}` label | Lead |
| `squad:{name}` | Pick up issue and complete the work | Named member |

### How Issue Assignment Works

1. When a GitHub issue gets the `squad` label, the **Lead** triages it — analyzing content, assigning the right `squad:{member}` label, and commenting with triage notes.
2. When a `squad:{member}` label is applied, that member picks up the issue in their next session.
3. Members can reassign by removing their label and adding another member's label.
4. The `squad` label is the "inbox" — untriaged issues waiting for Lead review.

## Rules

1. Assign one owner. A sensor or action starts with Integration; request help from PyBOINC when the RPC behavior needs verification or the bundled library needs a change.
2. The owner includes focused tests and user-facing documentation for new behavior. Bring in Tester for a specific verification gap or when independent validation is requested.
3. Answer simple factual questions directly. Summarize the relevant code path for someone learning Python.
4. Bring in Scribe only to merge durable decisions. Run Ralph only when the maintainer requests work monitoring.
5. Route `squad:{member}` issues to that member; Lead handles triage for the base `squad` label.
