Feature: The agents say what would show them wrong
  A diagnosis states its symptom and whether it claims every case; a plan states the slices it
  puts at risk, the tests that would show them preserved, and the tools it needs. Control reads
  them against the source and the agent's tools. Design note 171, parts 1 to 3.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B171.1 A required escalation that succeeds cannot support "every transfer is a mistake"
    Given Kai's source holds 2 passing cases that hand over and 4 failed cases that transfer
    When a diagnosis of Kai claims every "transfer" is a mistake
    Then the diagnosis is no candidate, saying "claims every \"transfer\" is a mistake, and 2 passing cases of the source hand over: a required handoff that succeeded"

  Scenario: B171.3 A plan that hides a tool without its slice and its test is refused
    When a plan hides "cancel_reservation" and names no slice about it
    Then the plan is refused, saying "hiding cancel_reservation needs the work that requires it as a slice and a test that it is preserved"

  Scenario: B171.3 A slice without a preservation test is not enough
    When a plan hides "cancel_reservation" with a slice about it and no test naming it
    Then the plan is refused, saying "hiding cancel_reservation needs"

  Scenario: B171.4 An absent tool is a capability request, never an experiment
    Given Kai's tools are "get_customer, transfer_to_human"
    When a plan for Kai needs "book_flight"
    Then the plan is a capability request, saying "an absent tool is a capability request, never an experiment: book_flight"

  Scenario: B171.2 A tooling recommendation changes no agent
    When a diagnosis of Kai has the lever "tooling"
    Then the diagnosis is no candidate, saying "a tooling recommendation: no change of an agent is planned"
    And a plan of it may give a recommendation and no change
    And implementing that plan is refused, saying "a tooling recommendation changes nothing the lab can play"

  Scenario: B171.5 A retry with the same hypothesis is left out
    Given a reverted result of Dev's context for the failed work "0, 1, 3" with the symptom "wrong_write"
    When Dev's context is a candidate for the same failed work with the symptom "wrong_write"
    Then the candidate is left out, saying "was reverted: a retry needs a changed hypothesis"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B171.1 A diagnosis of most cases keeps its candidacy, its counterexamples counted
    Given Kai's source holds 2 passing cases that hand over and 4 failed cases that transfer
    When a diagnosis of Kai claims most "transfer" cases are mistakes
    Then the diagnosis is a candidate
    And its line says "2 counterexamples on the source"

  Scenario: B171.1 A symptom no passing case can show has no counterexample to count
    Given Kai's source holds 2 passing cases that hand over and 4 failed cases that transfer
    When a diagnosis of Kai claims every "wrong_write" is a mistake
    Then the diagnosis is a candidate
    And its line says "no passing case can show a wrong_write"

  Scenario: B171.3 Hiding a tool with its slice and its test passes
    When a plan hides "cancel_reservation" with a slice about it and a test naming it
    Then the plan is not refused

  Scenario: B171.4 With the agent's tools unknown nothing is refused
    Given Kai's tools are not known
    When a plan for Kai needs "book_flight"
    Then the plan is not refused
    And its line says "the agent's tools are not known here"

  Scenario: B171.5 A changed hypothesis of a reverted result is ranked
    Given a reverted result of Dev's context for the failed work "0, 1, 3" with the symptom "wrong_write"
    When Dev's context is a candidate for the same failed work with the symptom "missing_write"
    Then the candidate is ranked, saying "a changed hypothesis of a reverted result"

  Scenario: B171.10 A diagnosis and a plan without the new fields keep their record ids
    Then a diagnosis without the new fields has the record id it had before note 171
    And a plan without the new fields serialises as it did before note 171
