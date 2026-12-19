---
title: Policy Lifecycle
description: Moves Policies, Standards and Controls from draft to approved and deprecated.
---

Policy Lifecycle lets people write Policies, Standards and Controls and moves them from draft to proposed, approved and deprecated. It sits behind the MCP tools of [MCP Interface](../mcp-interface/): the tools resolve the caller's identity, this component decides whether the caller may act, records the audit event and submits the graph write.

## Domain Concepts

### Policy / Standard / Control lifecycle status

Policy Lifecycle owns the human-authored creation path and the status workflow of Policy, Standard and Control: the valid transitions, the ownership and role gates, and the cascade through the tree. It adds no attributes. The attribute table of Policy is under [Company Merge](../company-merge/), and those of Standard and Control are under [Domain Mapper](../domain-mapper/). [Domain concepts and their components](../#domain-concepts-and-their-components) lists which component owns which concept.

#### Constraints

| Constraint | Description |
|---|---|
| Four-state workflow | `draft` → `proposed` → `approved` → `deprecated`, plus `proposed` → `draft` (reject or owner-revert) and `approved` → `deprecated` (auto-deprecation only, never a direct caller action) |
| Cascading | Every transition of a Policy cascades atomically, in one gateway group, to every Standard/Control in its tree — a Standard/Control never holds a status independent of its Policy's own transition |
| Owner-authored content, role-gated governance | Any authenticated caller may create a Policy and becomes its owner. Only the owner may `propose` or `revert` it. Its draft content may be edited by the owner, a `SystemOwner` or a `SystemAdmin`. Only a `PolicyManager` who is not the owner may `approve` or `reject`; self-approval is always blocked |
| Drafts visible to all authenticated callers | Any authenticated caller can read a Policy in every status, Draft included, through `get-policy` and `run-cypher` alike. No private state is offered: this keeps the graph free of per-caller visibility rules, so `run-cypher` needs no filtering. A confidential working state is reconsidered only if a customer needs one |
| Amendment via fork, not in-place edit | Amending an `approved` Policy mints a brand-new successor draft (`create-policy-draft` with `supersedes_policy_id`) that forks the prior tree's current content as new, independently-editable nodes, linked by a single Policy-level `SUPERSEDED_BY` edge — the prior tree's own nodes are never mutated |
| Auto-deprecation on approval | Approving a successor that supersedes an already-`approved` prior automatically cascades that prior's own tree to `deprecated`, as a second, separate audit event — never folded into the successor's own `policy.approve` event |
| Completeness gate | A Policy cannot be proposed with zero Standards attached (a Standard with zero Controls is never checked) |
| Governance edge | A Capability has at most one governing Policy (`GOVERNED_BY`). A fresh draft claims the Capabilities the caller names at creation; a fork claims none at creation and takes over the superseded Policy's Capabilities in the same operation as its own approval, so the approval never leaves a Capability with zero or two governors. If the superseded Policy's Capabilities changed between the pre-approval read and the approval, the approval changes nothing and fails with a named error |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`redis.exceptions` for read-side FalkorDB error translation; writes go through the Graph Write Gateway) | Python 3.14 | `ps-service/src/ps_service/policy_lifecycle/` | `ps_service.policy_lifecycle` |

### Graph and write path

Every action works on the single-tenant `policy_system` FalkorDB graph that Company Merge merges into, never on a per-regulation baseline graph.

Every graph write is submitted to the [Graph Write Gateway](../graph-write-gateway/) as a group. The component holds no other path to write to FalkorDB, and its FalkorDB handle is used for reads only. `ps-service/tests/policy_lifecycle/test_no_graph_write_path.py` fails if a write clause reaches a query.

- Each transition is one gateway group. A cascade is a `MergeProperty status` per node of the tree, as read just before the submit.
- An approval that deprecates a prior Policy uses two groups, one for the successor and one for the prior. They stay separate, each under its own `applied` audit row.
- Child ids are derived from the parent (`standard_id(policy_id, title)`, `control_id(standard_id, title)`), so adding the same child twice gives one node and one edge.

### Who may do what

The component uses the shared `ps_service.authz` role machinery and has no second gating mechanism:

- The `PolicyManager` gate for approve and reject is the request gate, injected as `enforce_policy_manager`. It records a denial as an `access.gate` audit row. It runs after the Policy is read, so an unknown id is reported first.
- The `SystemOwner`/`SystemAdmin` override for editing a draft reads the caller's roles with `resolve_active_roles`, and only when the caller is not the owner.

Its own rules (`require_owner`, `require_status`, `block_self_approval`, in `ps_service.policy_lifecycle.rules`) cover only the ownership and status checks specific to this component.

### Audit events

Creating a Policy and each of the status transitions records its own `policy.*` event through the shared Audit component:

- `applied` is written before the graph write, with `record_standalone_with_event_id`, so that its event id is the audit link of the group. If this row cannot be written, nothing is written to the graph.
- `failed` follows an `applied` event when the write then fails.
- `rejected` is written, before any graph write is attempted, when an ownership, status, self-approval or completeness check refuses the call, or when a title or a claimed Capability is refused at creation.

`failed` and `rejected` use `record_standalone`. Three refusals record no `policy.*` event: an unknown Policy id, a caller without `PolicyManager` (the gate writes its `access.gate` row instead), and a fork whose prior is missing or not `approved`.

The details of `policy.create_draft` and of each transition have a `capability_ids` field. It holds the claimed ids at creation and the moved ids when a fork is approved, and is empty for the other transitions. An `applied` event followed by a `failed` event for the same resource means the ids did not move.

The five draft-content tools are the deliberate exception: they record no audit event and rely on the generic started/succeeded/failed log entries of MCP Interface.

### Draft content edits

`update-policy-draft`, `add-standard-to-draft`, `update-standard-draft`, `add-control-to-draft` and `update-control-draft` share one check (`_authorize_draft_edit`): the caller is the owner, a `SystemOwner` or a `SystemAdmin`, and the node is in status `draft`. The three update tools apply exactly the fields the caller supplies. An omitted field keeps its value, and an explicit `None` clears it. The two add tools drop fields that are `None`.

### Forks and Capability claims

A fork (`create-policy-draft` with `supersedes_policy_id`) requires that the prior Policy exists and is `approved`. The successor's `version` is `str(int(prior_version) + 1)`. Its Standards and Controls are copies of the prior tree's current content; a caller-supplied `standards` or `capability_ids` argument is silently ignored.

On a fresh draft, `capability_ids` is optional. Every named Capability must exist and be ungoverned; otherwise nothing is created and the caller gets a named error. An absorbed Capability no longer exists, because a cleanup merge deletes it, so it can never be claimed, even by a race.

### Failures

A graph write fails when the gateway refuses the group, when its log or the PS state database is unavailable, when the group is committed but not yet applied, or when the graph is behind its log. The component then raises `PolicyLifecycleGraphUnavailableError` with the message `FalkorDB write failed: `, a sanitized text and the gateway error chained. Where an `applied` audit event was recorded, the `failed` one is recorded first.

A graph read that fails during the write step, after the `applied` row, raises the same error with a fixed text. Any other failed graph read propagates as `redis.exceptions.RedisError`, and MCP Interface turns it into a generic error. The driver's text never reaches the caller of a tool.

If the auto-deprecation of a prior fails, the successor stays `approved`, the prior stays `approved`, and a `failed` event for `policy.auto_deprecate` is recorded. Repeating the approval does not repair this: it is refused, because the successor is no longer `proposed`.

### Edge cases of the writes

Write behaviour:

1. The `GOVERNED_BY`, `SUPPORTED_BY`, `IMPLEMENTED_BY` and `SUPERSEDED_BY` edges carry the gateway `identity` property.
2. A lifecycle MCP tool fails closed without the gateway: it answers `error[<code>]:` and records no audit row. `get-policy` needs the gateway only when a backfill is needed.
3. A failed backfill or draft edit also surfaces as `PolicyLifecycleGraphUnavailableError` with a `FalkorDB write failed: ` message and leaks no raw driver error.
4. A group that is committed but not yet applied fails the call, because the graph must be caught up before a lifecycle call returns.
5. Creating a Policy that claims Capabilities, and moving Capabilities to an approved fork, are guarded by the log position and a second read checked in Python. An unrelated write to the graph between the read and the submit therefore also refuses them.
   The fork guard compares the prior's full governed set, so a Capability added to or removed from the prior after the read is a governance conflict.
   A refusal detected in Python logs nothing. When the position is refused, the legacy-edge stamp that went ahead stays logged; it carries no audit link and changes no data.
   Cascades, backfills and draft edits have no precondition and no lock.
6. A value the gateway cannot store (a reserved key, an empty list, a non-finite number) is refused with the persistence error before anything is written.
7. A draft edit that sets and clears fields is one atomic group.
8. A Standard or Control id forced under a different parent does not create a second node. Computed ids never lead to this case.
9. Stamping legacy edges costs one full-edge scan per write target, which is an accepted cost. Most writing calls have one target; an approval that also deprecates a prior has two, and a backfill that writes adds one. A call with nothing to write does no scan.
10. `MutationGroup.audit_event_id` is optional. Draft edits, backfills and the stamp ahead of them carry no audit link and have no `audit_events` row.
11. Creating a Policy is one atomic group, so a failure leaves no partial draft.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/policy_lifecycle/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/policy_lifecycle/service.py` | `create_policy_draft`, `get_policy`, `propose_policy`, `approve_policy`, `reject_policy`, `revert_policy_to_draft`, `update_policy_draft`, `add_standard_to_draft`, `update_standard_draft`, `add_control_to_draft`, `update_control_draft` — every public action this component exposes | CreatePolicyDraft, GetPolicy, ProposePolicy, ApprovePolicy, RejectPolicy, RevertPolicyToDraft, UpdatePolicyDraft, AddStandardToDraft, UpdateStandardDraft, AddControlToDraft, UpdateControlDraft |
| `ps-service/src/ps_service/policy_lifecycle/graph_writer.py` | `create_policy_draft`, `create_claimed_policy_draft`, `approve_fork_repoint`, `read_policy_tree`, `read_policy_tree_for_fork`, `read_fork_governance`, `read_capability_governors`, `find_existing_policy`, `find_standard_with_parent`, `find_control_with_parent`, `cascade_status`, `find_approved_prior`, `backfill_governance_status`, `update_policy_fields`, `add_standard_to_policy`, `update_standard_fields`, `add_control_to_standard`, `update_control_fields` — the FalkorDB read layer and primitive builders that turn a lifecycle write into gateway primitives, with no Cypher write text | (all of the above) |
| `ps-service/src/ps_service/policy_lifecycle/graph_submission.py` | `LifecycleSubmitter` and `lifecycle_submitter` (the gateway narrowed to what this component needs), `GraphWriteTarget` (submitter, graph name), `refuse_unstorable_values`, `submit_group` (stamps legacy edge identities once per target, submits and maps every gateway failure to `PolicyLifecycleGraphUnavailableError` with the `FalkorDB write failed: ` prefix), `read_log_position`, `ensure_stamped`, `require_caught_up`, `edge_identity` | (all write actions) |
| `ps-service/src/ps_service/policy_lifecycle/rules.py` | `PolicyLifecycleRuleContext`, `require_status`, `require_owner`, `block_self_approval` — the ABAC rules specific to this component | — |
| `ps-service/src/ps_service/policy_lifecycle/audit_actions.py` | Typed `details` models for `policy.create_draft`/`.propose`/`.approve`/`.reject`/`.revert`/`.auto_deprecate`, registered with the shared Audit component | — |
| `ps-service/src/ps_service/policy_lifecycle/errors.py` | `PolicyNotFoundError`, `PolicyDraftAccessDeniedError`, `PolicyTitleAlreadyExistsError`, `PolicyStandardNotFoundError`, `PolicyControlNotFoundError`, `PolicyIncompleteForProposalError`, `PolicyInvalidStatusTransitionError`, `PolicySelfApprovalBlockedError`, `PolicySupersedePriorNotApprovedError`, `PolicyCapabilityNotFoundError`, `PolicyCapabilityAlreadyGovernedError`, `PolicyGovernanceConflictError`, `PolicyLifecycleGraphUnavailableError`; `StaleGroupError` (internal: the log position moved before the submit) | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| CreatePolicyDraft | Mint a new draft Policy (optionally with Standard/Control children), owned by the caller; or, given `supersedes_policy_id`, fork a successor draft from an already-`approved` prior; for a fresh draft, optionally claim Capabilities via `capability_ids` | No (internal call — the `create-policy-draft` MCP tool resolves the caller's verified identity first) | Any authenticated caller (becomes the new Policy's owner); claiming Capabilities needs no further role | For a fork: `supersedes_policy_id` names an existing, currently-`approved` Policy. For `capability_ids` on a fresh draft: every id names an existing Capability that has no governing Policy | New Policy (`status="draft"`) plus any Standard/Control children exist; a fork's children are forked copies of the prior tree, never the caller-supplied `standards`; each claimed Capability is governed by the new draft, and a fork claims none | Submits one gateway group to `policy_system` (the Policy, its edges and children; a failure leaves no partial draft); records one `policy.create_draft` audit event, before the write on success, or after a title-collision rejection with no write attempted | FalkorDB, shared Audit component | Not yet set | No (a title collision leaves no partial write; re-attempting the same title always collides) | `PolicyTitleAlreadyExistsError` (a rejected audit event is recorded first, no write attempted); `PolicyNotFoundError`/`PolicySupersedePriorNotApprovedError` for a bad fork target; `PolicyCapabilityNotFoundError`/`PolicyCapabilityAlreadyGovernedError` for a bad or already-governed Capability id (a rejected audit event is recorded first, nothing written; a claim lost to a concurrent draft records `failed` with no ids moved); `PolicyLifecycleGraphUnavailableError` on a write failure after the audit event was already recorded |
| GetPolicy | Read a Policy plus its full Standard/Control tree | No (internal call) | Any authenticated caller, for a Policy in any status | None | Returns the Policy's fields and tree | None when the tree is complete (read-only); a pre-existing node's missing `status`/`version` is healed by `backfill_governance_status` as one gateway group with no audit link (the call then needs the gateway) | FalkorDB | Not yet set | Yes | `PolicyNotFoundError` (no audit event, because reads are not audited); `PolicyLifecycleGraphUnavailableError` when a needed backfill fails |
| ProposePolicy | Propose a draft Policy, cascading its whole tree to `proposed` | No (internal call) | Owner only | Policy is `draft`; ≥1 Standard attached | Policy and tree now `proposed` | Submits one gateway group; records one `policy.propose` audit event (`applied` or `rejected`) | FalkorDB, shared Audit component | Not yet set | No. A refused call can be repeated while the Policy is still `draft`. A repeat after success is refused with `PolicyInvalidStatusTransitionError` and changes nothing | `PolicyNotFoundError`/`PolicyDraftAccessDeniedError`/`PolicyInvalidStatusTransitionError`/`PolicyIncompleteForProposalError`/`PolicyLifecycleGraphUnavailableError` |
| ApprovePolicy | Approve a proposed Policy, cascading its whole tree to `approved`; auto-deprecates an approved prior this Policy supersedes | No (internal call) | `PolicyManager` (exact-match role), and NOT the owner | Policy is `proposed` | Policy and tree now `approved`; a superseded, still-`approved` prior (if any) now `deprecated`; for a fork, the Capabilities the superseded Policy governed are now governed by this Policy (a fork whose superseded Policy governs none approves without moving any edge) | Submits up to two gateway groups (the successor with its fork repoint, then the auto-deprecated prior); records `policy.approve` (carrying the `capability_ids` moved) and, if applicable, a separate `policy.auto_deprecate` audit event | FalkorDB, shared Authorization component, shared Audit component | Not yet set | No. A repeat after success is refused with `PolicyInvalidStatusTransitionError` and changes nothing | `AccessDeniedError` (raised by the role gate, which records an `access.gate` row and no `policy.approve` event)/`AuthorizationStoreUnavailableError`/`PolicyNotFoundError`/`PolicySelfApprovalBlockedError`/`PolicyInvalidStatusTransitionError`/`PolicyGovernanceConflictError` (the superseded Policy's Capabilities changed during approval: nothing changed, a `failed` audit event follows the `applied` one)/`PolicyLifecycleGraphUnavailableError` |
| RejectPolicy | Reject a proposed Policy, cascading its whole tree back to `draft` | No (internal call) | `PolicyManager` (exact-match role), and NOT the owner | Policy is `proposed` | Policy and tree back to `draft` | Submits one gateway group; records one `policy.reject` audit event | FalkorDB, shared Authorization component, shared Audit component | Not yet set | No. A repeat after success is refused with `PolicyInvalidStatusTransitionError` and changes nothing | Same errors as ApprovePolicy, except `PolicyGovernanceConflictError`; nothing is auto-deprecated |
| RevertPolicyToDraft | Owner-only withdrawal of a proposed Policy back to `draft`, with no RBAC gate at all | No (internal call) | Owner only (a non-owner `PolicyManager` is rejected the same as anyone else) | Policy is `proposed` | Policy and tree back to `draft` | Submits one gateway group; records one `policy.revert` audit event | FalkorDB, shared Audit component | Not yet set | No. A repeat after success is refused with `PolicyInvalidStatusTransitionError` and changes nothing | `PolicyNotFoundError`/`PolicyDraftAccessDeniedError`/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
| UpdatePolicyDraft | PATCH a subset of a draft Policy's own content fields | No (internal call) | Owner or `SystemOwner`/`SystemAdmin` | Policy is `draft` | Named fields updated; omitted fields unchanged, explicit `None` clears | Submits one gateway group with no audit link; no audit event | FalkorDB, Graph Write Gateway, shared Authorization component | Not yet set | Yes (re-applying the same fields is a no-op write) | `PolicyNotFoundError`/`PolicyDraftAccessDeniedError`/`AuthorizationStoreUnavailableError` (when a caller who is not the owner is checked)/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
| AddStandardToDraft | Add a new Standard under a draft Policy | No (internal call) | Owner or `SystemOwner`/`SystemAdmin` of the parent Policy | Parent Policy is `draft` | New Standard (`status="draft"`, `implementation_status="draft"` unless supplied) exists, `SUPPORTED_BY`-linked | Submits one gateway group with no audit link; no audit event | FalkorDB, Graph Write Gateway, shared Authorization component | Not yet set | Yes (the Standard id is derived from the parent Policy and the title, so the same title under the same parent is always one node; repeating the same content changes nothing and logs nothing, and different content updates that node) | `PolicyNotFoundError`/`PolicyDraftAccessDeniedError`/`AuthorizationStoreUnavailableError` (when a caller who is not the owner is checked)/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
| UpdateStandardDraft | PATCH a subset of a draft Standard's own content fields | No (internal call) | Owner (of the root Policy) or `SystemOwner`/`SystemAdmin` | The Standard itself is `draft` | Named fields updated | Submits one gateway group with no audit link; no audit event | FalkorDB, Graph Write Gateway, shared Authorization component | Not yet set | Yes | `PolicyStandardNotFoundError`/`PolicyDraftAccessDeniedError`/`AuthorizationStoreUnavailableError` (when a caller who is not the owner is checked)/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
| AddControlToDraft | Add a new Control under a draft Standard | No (internal call) | Owner (of the root Policy) or `SystemOwner`/`SystemAdmin` | Parent Standard is `draft` | New Control (`status="draft"`, `implementation_status="planned"` unless supplied) exists, `IMPLEMENTED_BY`-linked | Submits one gateway group with no audit link; no audit event | FalkorDB, Graph Write Gateway, shared Authorization component | Not yet set | Yes (the Control id is derived from the parent Standard and the title, so the same title under the same parent is always one node; repeating the same content changes nothing and logs nothing, and different content updates that node) | `PolicyStandardNotFoundError`/`PolicyDraftAccessDeniedError`/`AuthorizationStoreUnavailableError` (when a caller who is not the owner is checked)/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
| UpdateControlDraft | PATCH a subset of a draft Control's own content fields | No (internal call) | Owner (of the root Policy) or `SystemOwner`/`SystemAdmin` | The Control itself is `draft` | Named fields updated | Submits one gateway group with no audit link; no audit event | FalkorDB, Graph Write Gateway, shared Authorization component | Not yet set | Yes | `PolicyControlNotFoundError`/`PolicyDraftAccessDeniedError`/`AuthorizationStoreUnavailableError` (when a caller who is not the owner is checked)/`PolicyInvalidStatusTransitionError`/`PolicyLifecycleGraphUnavailableError` |
