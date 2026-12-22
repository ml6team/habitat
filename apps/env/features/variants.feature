Feature: Environment variants reshape a train task without reaching the grader
  A variant replays setup calls after reset, runs EnvHarness rules only in the sandbox on a
  copy of the state, and can make the customer give up. A hook that writes to its copy is a
  verifier touch: refused, switched off and logged. Design note 026.

  Scenario: B026.1 A variant runs only on the train task it was written for
    When a session is opened on the sealed task "t2" with a variant for "t2"
    Then it is refused
    When a session is opened on the validation task "t3" with a variant for "t3"
    Then it is refused
    When a session is opened on task "t1" with a variant for "t3"
    Then it is refused
    And no state was reset

  Scenario: B026.2 Rules need a sandbox
    Given a runtime without a component host
    When a session is opened on task "t1" with a variant whose rules block every cancel
    Then it is refused naming the missing sandbox

  Scenario: B026.3 A hook that writes to its state is refused, switched off and logged
    Given a session on task "t1" with a variant whose rules cancel order "o3" in the state they see and block the first cancel
    When the agent calls "look" for order "o1"
    And the agent calls "cancel" for order "o1"
    Then order "o3" is still pending in the session's state
    And the first cancel was not blocked
    And the record lists a verifier touch on call 0 in "filter_action" naming "/orders/o3"
    And the component was not called again after the touch

  Scenario: B026.5 A failing component is switched off and the call goes on unhooked
    Given a session on task "t1" with a variant whose rules raise on every call
    When the agent calls "cancel" for order "o1"
    And the agent calls "look" for order "o3"
    Then both calls ran on the environment
    And the record lists one component error
    And the component was called once

  Scenario: B026.6 An unreachable start state is refused
    When a session is opened on task "t1" with a variant whose setup cancels order "o9"
    Then it is refused naming the setup call "cancel"

  Scenario: B026.7 Component writes apply only where the runtime allows the exposed mode
    When a session is opened on task "t1" asking for component writes to apply
    Then it is refused

  Scenario: B026.9 Setup calls build the start state and stay out of the conversation
    When a session is opened on task "t1" with a variant whose setup cancels order "o3"
    Then order "o3" is cancelled in the session's state
    And the record's initial digest differs from its base digest
    And no setup call is in the transcript or the call log

  Scenario: B026.10 A blocked call never reaches the environment
    Given a session on task "t1" with a variant whose rules block every cancel
    When the agent calls "cancel" for order "o1"
    Then the agent's result is an error starting "[blocked]"
    And order "o1" is still pending in the session's state
    And the call log entry is marked blocked with equal digests

  Scenario: B026.11 A rewritten observation is shown, and the environment's own result is kept
    Given a session on task "t1" with a variant whose rules rewrite every look as "status unclear"
    When the agent calls "look" for order "o1"
    Then the agent's result is "status unclear"
    And the call log entry keeps "pending" as the result and "status unclear" as shown

  Scenario: B026.12 An impatient customer walks away
    Given a session on task "t1" with a scripted customer and a variant with patience 1
    When the agent says "One moment please."
    Then the customer's last line is the walk-away line
    And the session ended with "customer_walked_away"

  Scenario: B026.13 Rules that draw from random decide the same on a replay
    Given two sessions on task "t1" with seed 7 and a variant whose rules block a cancel when random draws below 0.5
    When the agent calls "cancel" for order "o1" in both
    Then both sessions decided the same

  Scenario: B026.14 In the exposed mode a hook's write lands outside the call log
    Given a runtime that allows the exposed mode
    And a session on task "t1" asking for component writes to apply, with a variant whose rules cancel order "o3" in the state they see
    When the agent calls "look" for order "o1"
    Then order "o3" is cancelled in the session's state
    And no call log entry cancels order "o3"
    And the record says component writes were applied

  Scenario: B026.16 A rule counts attempts from the episode's history, not its own memory
    Given a session on task "t1" with a variant whose rules block a cancel the agent has not tried before
    When the agent calls "cancel" for order "o1"
    And the agent calls "cancel" for order "o1"
    Then the first cancel was blocked and the second went through
