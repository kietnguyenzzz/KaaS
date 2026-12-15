# Workflow Design — Content Review & Human Approval

Implemented in:
- `app/kaytiee/models/review.py`
- `app/kaytiee/models/content.py`

---

## 1. Content Review States

Every `ContentProject` starts in `draft` and moves through an explicit state machine:

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> researching
    draft --> processing
    draft --> failed

    researching --> draft
    researching --> processing
    researching --> failed

    processing --> ready_for_review
    processing --> failed

    ready_for_review --> approved : HUMAN only
    ready_for_review --> changes_requested : HUMAN only + note required

    changes_requested --> draft
    changes_requested --> researching
    changes_requested --> processing

    approved --> published : HUMAN only
    approved --> changes_requested : HUMAN only + note required

    failed --> draft
    failed --> researching
    failed --> processing

    published --> [*]
```

---

## 2. Enforced Rules

1. **No skipping review:** `published` is only reachable from `approved`, and `approved` is only
   reachable from `ready_for_review`.
2. **Human-only decisions (`HUMAN_ONLY_TARGETS`):** Transitions into `approved`,
   `changes_requested`, and `published` require `actor.kind == ActorKind.HUMAN`. Any `SYSTEM`
   actor attempting these transitions raises `InvalidTransitionError`.
3. **Mandatory feedback on rejection:** Moving to `changes_requested` requires a non-empty `note`
   explaining what must be fixed.
4. **Revocable approval:** An `approved` project can be sent back to `changes_requested` before
   publishing.
5. **Recoverable failures:** Any `failed` project can return to `draft`, `researching`, or
   `processing` for retry.
6. **Terminal publication:** `published` has no outgoing transitions.
7. **Audit trail:** Every valid transition appends a `ReviewEvent` (`from_status`, `to_status`,
   `actor`, `note`, UTC timestamp) to `ContentProject.history`.

---

## 3. Data Provenance Rules (`ProductFact`)

To prevent fabricated claims during research and script generation:
- `verified` facts **must** include a valid `source_url` and a non-empty `value`.
- `unavailable` facts **must not** carry a `value` (`value is None`).
- `ai_analysis`, `inference`, and `unverified` facts must carry a `value` and are kept distinct from
  verified facts.
