Feature: The harness learner proposes only tools the sessions offer and a retrieval the window holds
  The round's request carries what the agent's sessions offer and its context window. A
  candidate that names a tool no session offers, or chooses a retrieval the window cannot
  hold, scores 0 with the reason and submits no job; the background lists the tools.
  Design note 065.

  Background:
    Given the seed profile of "robin" and the default envelope
    And sessions that offer "find_member", "get_loans" and "renew_loan" in "desk"
    And a job API that fails every episode

  Scenario: B065.5 A candidate that hides a tool no session offers scores 0 and submits no job
    When a candidate that hides "lookup_first" is evaluated on train task "1"
    Then it scores 0
    And its side information names "lookup_first"
    And its side information names "find_member"
    And no job was submitted

  Scenario: B065.5 A candidate with a tool note for no offered tool scores 0 and submits no job
    When a candidate with a tool note for "renew_member" is evaluated on train task "1"
    Then it scores 0
    And its side information names "renew_member"
    And no job was submitted

  Scenario: B065.5 A candidate that names offered tools reaches the job API
    When a candidate that hides "renew_loan" is evaluated on train task "1"
    Then a job was submitted

  Scenario: B065.5 The background lists the tools the sessions offer
    When the round's background is written
    Then it names "find_member", "get_loans" and "renew_loan"

  Scenario: B065.5 A round's result keeps only candidates that name offered tools
    Given a reflection model that proposes the seed with "lookup_first" hidden
    And a job API that passes an episode only with "argument_repair" on
    When a harness round runs with a budget of 10 on 4 train and 2 validation tasks
    Then the round returns the seed only
    And every profile the job API saw was the seed's
