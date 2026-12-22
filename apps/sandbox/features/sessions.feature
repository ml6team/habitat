Feature: One warm sandbox per episode, a fresh interpreter per hook call
  A version 2 plugin's hooks run in a session: one hardened container (or pool worker) serves
  the whole episode, each hook call runs in a fresh interpreter inside it, a composite tool's
  broker calls cross as frames, and the session's container is gone when it closes. The suite
  runner knows version 2's steps and judges in another process. Design note 108 §5, §8.

  Scenario: B108.14 A version 2 suite's steps mean what they say
    Given the plugin "lookup_before_write" and its version 2 suite
    When the suite runs through the worker
    Then every scenario passes
    And the cases cover a state before and after the hook and a refused write

  Scenario: B108.14 A composite tool's suite drives the broker's cassette
    Given the plugin "find_order" and its version 2 suite
    When the suite runs through the worker
    Then every scenario passes
    And a candidate that asks the cassette for an unscripted tool fails

  Scenario: B108.13 Each hook call runs in a fresh interpreter in one session
    Given a session over a plugin that counts its calls in a module-level list
    When three hook calls run in the session
    Then each call saw an empty list
    And the session answered the three calls over one connection

  Scenario: B108.13 A broker request crosses as a frame and its answer comes back
    Given a session over the composite tool "find_order"
    When the agent calls it and the session asks for "find_user_id_by_email"
    And the broker's answer is sent back
    Then the session asks for "get_order_details" next
    And after its answer the call's decision is the composite's content

  @docker
  Scenario: B108.13 One container serves the session and is gone when it closes
    Given the docker backend under the configured runtime
    When a session runs three hook calls and closes
    Then one container served all three
    And no container of the session is left
