Feature: The grader verifies triage and keeps the gold labels
  Labels come from the pack's process_of over gold calls; the grader answers only correct or
  not on open tasks, and sealed triage only in aggregates for the gate. Design note 044.

  Scenario: B044.1 A sealed task's label is never checked
    Given a workspace whose pack declares processes
    When triage label "cancel" is checked for sealed task "s1"
    Then it is refused with status 403
    And the answer names no label

  Scenario: B044.2 An open task's check answers correct and nothing else
    Given a workspace whose pack declares processes
    When triage label "cancel" is checked for train task "v1"
    Then the answer is exactly correct true
    When triage label "inform" is checked for train task "v1"
    Then the answer is exactly correct false

  Scenario: B044.3 A pack without processes cannot check triage
    Given a workspace whose pack declares no processes
    When triage label "cancel" is checked for train task "v1"
    Then it is refused with status 422

  Scenario: B044.10 Sealed triage runs each opening once and answers aggregates
    Given a workspace whose pack declares processes
    And a candidate whose triage answers each task's process and an incumbent whose triage names no label
    When the grader runs sealed triage
    Then the answer reports 3 tasks with a candidate rate of 1.0 and an incumbent rate of 0.0
    And each sealed opening was opened once per seed with the token and never graded
    And no sealed task id, label or transcript appears in the answer

  Scenario: B044.10 Without the sealed token sealed triage runs nothing
    Given a workspace whose pack declares processes
    And a grader that holds no sealed token
    When the grader runs sealed triage
    Then it is refused saying the grader holds no sealed token

  Scenario: B044.11 Sealed episodes can carry sealed triage
    Given a workspace whose pack declares processes
    And a candidate whose triage answers each task's process and an incumbent whose triage names no label
    When the grader runs the sealed evidence with triage arms
    Then the sealed evidence carries triage with a candidate rate of 1.0
    When the grader runs the sealed evidence without triage arms
    Then the answer has no triage field
