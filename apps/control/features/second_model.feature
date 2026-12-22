Feature: The second model of the harness's agents reads on a route of its own
  An agent of the harness asks a second model the questions its code asks in bulk. It was
  asked on the reflector's route, whose settings are a prompt learner's: every ask reasoned
  to its cap and one in five answers was cut off. The second model is now the profile's
  route for the role `read.<agent>`, with a reading task's settings, and a move records what
  the second model cost. The learn service is a fake: no model is called. Design note 164.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B164.2 An agent whose reading role the workspace does not declare is not started
    Given a workspace that declares no "read.diagnostic" role
    And an agent "diagnose" for the loop "loop-2" on a lab runner model
    When control runs the agent
    Then the agent is not started and the error names the role "read.diagnostic"
    And the learn service was asked nothing

  Scenario: B164.1 The second model is never the reflector's route
    Given the commerce demo's workspace on the profile "workstation_fast"
    And an agent "diagnose" for the loop "loop-2" on a lab runner model
    When control runs the agent
    Then the request's second model is not on a "reflect." role

  # --- What happens ---------------------------------------------------------------------------

  Scenario Outline: B164.1 Each agent's second model is its own reading route, tagged as the ask is
    Given the commerce demo's workspace on the profile "workstation_fast"
    And an agent "<agent>" for the loop "loop-2" on a lab runner model
    When control runs the agent
    Then the request's model is on the role "reflect.gepa@claude-code"
    And the request's second model is on the role "<role>"
    And the request's model and second model each send the tag "harness/<agent>-loop-2/-"

    Examples:
      | agent     | role             |
      | diagnose  | read.diagnostic  |
      | review    | read.diagnostic  |
      | plan      | read.performance |
      | implement | read.performance |
      | track     | read.tracker     |
      | lab       | read.lab         |

  Scenario Outline: B164.3 A profile with a lab runner reads on its reflector's model, with reasoning off
    Given the commerce demo's workspace on the profile "<profile>"
    Then the route of "read.diagnostic" names the model the route of "reflect.gepa" names
    And the route of "read.diagnostic" has reasoning off, temperature 0 and 1024 output tokens

    Examples:
      | profile          |
      | local            |
      | local_fast       |
      | workstation      |
      | workstation_fast |
      | workstation_9b   |
      | workstation_35b  |

  Scenario: B164.6 A move records what the second model cost its agent
    Given an agent's use of 11 calls to the second model in 42.5 seconds with 3 cut off
    When a move is recorded with that use
    Then the move holds 11 asks of the second model, 42.5 seconds and 3 cut off

  Scenario: B164.6 A move of several asks of an agent holds their sum
    Given an agent's use of 11 calls to the second model in 42.5 seconds with 3 cut off
    And another use of 4 calls to the second model in 10.0 seconds with 1 cut off
    When a move is recorded with those uses
    Then the move holds 15 asks of the second model, 52.5 seconds and 4 cut off

  Scenario: B164.6 A move that asked the second model nothing holds zeros
    Given an agent's use of 0 calls to the second model in 0.0 seconds with 0 cut off
    When a move is recorded with that use
    Then the move holds 0 asks of the second model, 0.0 seconds and 0 cut off
    And the move's record names no field of the second model

  Scenario: B164.6 The learn service's answer carries the second model's seconds and cut-off count into the use
    Given a learn service's diagnosis answer of 19 calls to the second model in 575.0 seconds with 6 cut off
    When control reads the agent's use from it
    Then the use holds 19 calls, 575.0 seconds and 6 cut off
