Feature: The context round searches every module that runs and every section a learner writes
  The round's candidate holds the instructions of the modules that run, the tool guides, the
  playbook and the exemplars. GEPA walks them round-robin; each component has its own
  proposal: GEPA's instruction proposal, the same over the guides, the curator's deltas merged
  deterministically, and bootstrapped exemplars without a model call. Acceptance feeds a
  ledger of paired counts. The real GEPA engine runs against a scripted job API and a
  scripted reflection model. Design note 107 §4, §5, §7.

  Scenario: B107.15 A parent without planner instructions seeds the round with the default
    Given an active context with instructions for "triage" and "resolve"
    And a round request whose components are "resolve" and "planner"
    When the round's seed candidate is built
    Then it holds the planner's default instructions

  Scenario: B107.16 A playbook child is the merge of the curator's deltas
    Given a round request whose components are "playbook"
    And a scripted reflection model that answers with the delta add a pitfall citing the first train episode
    When the round runs on a scripted job API
    Then a candidate's playbook holds that pitfall with the source "reflection"
    And its citation is a train episode of the round

  Scenario: B107.16 An exemplars child is a selection of the round's passing train demonstrations
    Given a round request whose components are "exemplars"
    And a scripted job API whose train episodes pass
    When the round runs on a scripted job API
    Then a candidate holds exemplars built from the round's passing train episodes
    And no reflection call was made for them

  Scenario: B107.16 A guides child holds only the agent's tools
    Given a round request whose components are "tool_guides" with the tools "find_user" and "get_order"
    And a scripted reflection model that answers guides for "get_order" and "drop_tables"
    When the round runs on a scripted job API
    Then a candidate's guides hold "get_order" only

  Scenario: B107.16 An unreadable guides answer keeps the parent's guides
    Given a round request whose components are "tool_guides" with the tools "find_user" and "get_order"
    And a scripted reflection model that answers "I cannot help with that."
    When the round runs on a scripted job API
    Then no candidate's guides differ from the active context's

  Scenario: B107.16 The round reports the ledger's paired counts
    Given a round request whose components are "playbook"
    And a scripted reflection model that answers with the delta add a strategy citing the first train episode
    And a scripted job API on which the child passes a task the parent failed, with the item delivered
    When the round runs on a scripted job API
    Then the result's counts give that item 1 helpful

  Scenario: B107.16 Every component is searched in one round
    Given a round request whose components are "playbook", "exemplars", "resolve" and "tool_guides"
    And a scripted reflection model that answers each component's prompt
    When the round runs on a scripted job API with room for four iterations
    Then each component was proposed once, in that order
    And the result carries every candidate's sections
