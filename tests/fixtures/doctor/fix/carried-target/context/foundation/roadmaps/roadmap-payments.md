---
project: "Example clinic"
roadmap: payments
version: 1
status: waiting
backlog: context/backlog/roadmap-payments/
trigger: "the owner opens a payment provider account"
created: 2026-10-15
updated: 2026-10-15
---

# Roadmap payments: deposits at booking

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **PY-1** | `deposit-at-booking` | a deposit is taken at booking | — | autonomous | blocked (provider account) |
| **PY-2** | `slot-model-later` | slots computable from the later list | — | autonomous | carried (to roadmap.md BK-1, #5) |

## Items

### PY-2: Slot model
- **Change ID:** `slot-model-later`
- **Status:** carried (to roadmap.md BK-1, #5)

## Owner decisions and checks
- [ ] **PY-1**: pick the payment provider. Gates PY-1.
