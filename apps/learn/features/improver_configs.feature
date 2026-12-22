Feature: The learners read their round's improver config, and its seed changes nothing
  Control sends each learner the settings of the config the round runs under. A seed config
  reproduces the request sent before Phase 7; a reflection preamble, objective and background
  additions and writer instructions reach the model. Design note 048.

  Scenario: B048.9 A context round without a preamble leaves GEPA's reflection template alone
    Given a context request without a reflection preamble
    When the context round's GEPA arguments are built
    Then GEPA is given no reflection template

  Scenario: B048.11 A reflection preamble goes before GEPA's own template, which keeps its placeholders
    Given a context request with the reflection preamble "Name the failed check first."
    When the context round's GEPA arguments are built
    Then GEPA's reflection template starts with "Name the failed check first."
    And the template holds "<curr_param>" and "<side_info>"

  Scenario: B048.11 Objective and background additions follow the harness learner's own text
    Given a harness request with the objective addition "Prefer fewer tool calls." and the background addition "Robin serves a library desk."
    When the harness round's objective and background are built
    Then the objective ends with "Prefer fewer tool calls."
    And the background ends with "Robin serves a library desk."
    And without additions both are the harness learner's own text
