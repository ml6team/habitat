# ADR-020. The information rule: content is context, the mechanism inside one agent's loop is harness, what the organisation provides to every role is environment

Status: accepted, 16 Oct 2026 (milestone L2). Design note 107. Amends ADR-014's harness profile: tool notes leave it. Builds on ADR-019 (claims come only from the comparison), which compares layers one at a time and therefore needs every intervention to belong to exactly one layer.

## Context

The layer comparison (note 105) optimises each layer from the same frozen baseline and attributes a candidate's gain to the one layer it changed. That attribution is only as clean as the boundary between layers. Today the boundary leaks in both directions:
- **Content sits in the harness.** A harness profile holds `tool_notes`, text the agent reads beside a tool's description. The harness learner rewrites it, so a harness gain may be a context gain.
- **Mechanism has no home.** Context v2 (note 107) adds a playbook and exemplars that are delivered by situation, not all at once. Selecting which items an episode sees is a mechanism, not content.
- **The environment layer is about to become organisation and process design** (L4), including just-in-time information that the organisation assembles for every role. Without a rule, the same "fetch the right information before the step" could be built as context, harness or environment, and three layers would claim it.

Research 04 §9 draws the operational boundary by what changes and who owns it. Research 02 §1 and §2 separate the catalogues of mechanism (H1 to H15) and content (C1 to C9) the same way.

## Decision

1. **Context is content the agent carries:** instructions per module, the policy digest, playbook items, exemplars and tool guides (note 107). The context layer's optimisers change content only.
2. **Harness is the mechanism inside one agent's loop that selects, compresses, retrieves, checks or calls during a run:** the profile's settings, built-in middlewares, sub-agents and plugins (ADR-017, and L3's protocol). How many playbook items and exemplars an episode receives, and how they are chosen, is harness (`playbook_k`, `exemplar_k`, the built-in selection by scope; note 107 §3). A code component that retrieves playbook items ("experience retrieval") is harness.
3. **Environment is what the organisation provides to every role that needs it:** the case record, handoff notes, records fetched before a step starts, the policy excerpt for a case type, knowledge sources with their authority and freshness rules (L4). A shared service that assembles information for every actor is environment, even when its output reaches the agent as text.
4. **Tool notes move to the context.** A harness profile's `tool_notes` still loads and still applies, so every recorded profile keeps its id and its behaviour. No harness candidate may change them: the envelope check refuses it whatever a workspace's `envelope.yaml` lists. New tool text is a context tool guide, and a guide replaces a profile's note for the same tool.
5. **A change that touches two layers is a combined intervention,** labelled with both layers and evaluated as one; it is never attributed to either layer alone. The comparison's factorial (note 105 §6) is where combinations are measured.

## Consequences

- A context candidate and a harness candidate can be composed in the factorial without either overwriting the other's text: their fields are disjoint.
- The harness learner loses one lever (tool notes) and gains two settings (`playbook_k`, `exemplar_k`), both omitted from a profile at their defaults, so recorded profiles keep their ids.
- Every L4 information intervention must say which of the three it is before it is built; the default for anything delivered to more than one role is environment.
- Old workspaces whose envelope lists `tool_notes` keep validating; the list entry has no effect.

## Alternatives rejected

- **Keep tool notes in the harness and add guides to the context too:** two sources of text for the same tool, optimised by two layers, is the leak this rule exists to close.
- **Put `playbook_k` in the context:** a context candidate could then win by delivering more or fewer items, a mechanism change attributed to content.
- **Classify by where the code runs:** the rollout runs harness and context alike; ownership and what changes is the boundary that survives L4's shared services.
