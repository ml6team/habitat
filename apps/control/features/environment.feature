Feature: Control runs the environment search's episodes and records the round
  The search reaches the department only through the job API: train tasks only, a verdict for
  every solvability check and never gold, every rollout an episode in the run. Design note 027.

  Scenario: B027.1 A variant on a validation or sealed task is refused before a session opens
    Given a round's job API for agent "ava"
    When the search asks for an episode on a variant of the validation task "7"
    Then it is refused as forbidden
    When the search asks for an episode on a variant of a sealed retail task
    Then it is refused as forbidden
    And no session was opened

  Scenario: B027.3 A rollout with a verifier touch is recorded as such
    Given a round's job API for agent "ava"
    And an env runtime whose record of the next episode lists a verifier touch
    When the search asks for an episode on a variant of task "1"
    Then the run records a verifier touch for that episode and variant

  Scenario: B027.4 A solvability check answers with a verdict only
    Given a round's job API for agent "ava"
    And a grader whose answer to the next check also carries the record it graded
    When the search asks whether a variant of task "1" is solvable
    Then the answer holds whether it is solvable and its reasons
    And it holds no tool call, argument or state

  Scenario: B143.42 A variant the env runtime refuses to set up is not solvable, never an error
    Given a round's job API for agent "ava"
    And a grader that answers the next check with the env runtime's refusal of the variant's setup
    When the search asks whether a variant of task "1" is solvable
    Then the answer says it is not solvable, naming the refused setup

  Scenario: B027.9 A round is recorded from control's ledger
    Given a scripted search that evaluates two variants of task "1" with 2 rollouts each and claims to have spent 1 rollout
    When the environment round runs for retail
    Then both variants are registered with their parents
    And the run holds 4 episodes on those variants, each naming its variant
    And the round is recorded with 4 rollouts spent and its tree

  Scenario: B144.32 An environment round asks its search for the nearest variant outside the band only when told
    Given a scripted search that evaluates two variants of task "1" with 2 rollouts each and claims to have spent 1 rollout
    When the environment round runs for retail
    Then its search was not asked for the nearest variant outside the band
    When the environment round runs for retail, asking for the nearest variant outside the band
    Then its search was asked for the nearest variant outside the band

  Scenario: B100.4 An environment round carries the usage its search reported
    Given a scripted search that evaluates two variants of task "1" with 2 rollouts each and claims to have spent 1 rollout
    And whose designer reported 3 calls on "design.envsearch"
    When the environment round runs for retail
    Then the round carries the search's usage on "design.envsearch"

  Scenario: B100.6 In the image the search runs envsearch's own interpreter
    When the search's command is built with HABITAT_ENVSEARCH_PYTHON "/opt/envsearch/bin/python"
    Then the command is "/opt/envsearch/bin/python -I -m habitat_envsearch search"

  Scenario: B100.6 Natively the search runs envsearch through uv
    When the search's command is built without HABITAT_ENVSEARCH_PYTHON
    Then the command is "uv run --frozen --project <checkout>/apps/envsearch python -m habitat_envsearch search"

  Scenario: B102.7 A round's task lists hold no adopted curriculum (B027.12 superseded)
    Given retail's adopted curriculum holds a variant of task "1"
    When a context round asks for its task lists
    Then no train or validation item names a variant
