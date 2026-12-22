@tau
Feature: τ's evaluator, wrapped and patched from our side
  The grader runs τ's own evaluator at a pinned commit. Two open upstream bugs
  are fixed by a patch module with tests that reproduce them. Design note 007.

  Scenario: B007.4 An empty judge verdict is not a pass (upstream issue 554)
    Given the NL judge returns an empty verdict list
    When τ's evaluator scores the assertions with our patch loaded
    Then the result is not a full pass

  Scenario: B007.4 One verdict cannot pass two assertions (upstream issue 554)
    Given two NL assertions and a judge reply with one verdict
    When τ's evaluator scores the assertions with our patch loaded
    Then the result is not a full pass

  Scenario: B007.5 A fenced judge reply parses (upstream issue 555)
    Given the NL judge wraps its JSON reply in a Markdown code fence
    When τ's evaluator scores the assertions with our patch loaded
    Then it parses the reply rather than crashing

  Scenario: B007.7 Every gold replay verifies
    Given the pinned τ data for retail, telecom, airline and banking_knowledge
    When every task with gold actions is replayed on a fresh environment
    Then each verifies, except tasks listed with a reason as known issues
