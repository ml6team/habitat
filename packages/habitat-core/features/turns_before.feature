Feature: The turns before a failed visit's located decision, for the planner
  The planner reads each failed visit of the loop's agent beside its located sentence: the
  turns before the located decision, at most twelve, the agent's replies and calls with their
  arguments, the tools' results and the customer's messages, each cut to 300 characters.
  Design note 144 §10 (B144.37).

  Scenario: B144.37 The turns before the decision, at most twelve, each in words and cut to 300 characters
    Given a recorded visit of 20 turns, the policy first, one tool result 400 characters long
    When the turns before its turn 16 are read
    Then they are the 12 turns before it, in order, the policy left out
    And each reads who said, called or answered what, at most 300 characters

  Scenario: B144.37 A decision at the transcript's end reads the last turns, never a turn past it
    Given a recorded visit of 20 turns, the policy first, one tool result 400 characters long
    When the turns before its turn 20 are read
    Then they are the 12 turns before it, in order, the policy left out

  Scenario: B144.37 A decision near the start reads the few turns before it, without the policy
    Given a recorded visit of 20 turns, the policy first, one tool result 400 characters long
    When the turns before its turn 3 are read
    Then they are the 2 turns before it, in order, the policy left out
