Feature: Episodes in parallel take slots per backend, ramp up and back off
  A backend's pacing says how many episodes may call it at once, how a run ramps up to
  that, when sustained throttling halves it, and how long a throttled call waits before
  it tries again. The policy is pure; the shells only sleep and count. Design note 069.

  Scenario: B069.3 The slots are never exceeded
    Given a backend with 4 slots that starts at 4
    And 4 episodes are in flight
    When another episode asks for a slot
    Then it is refused
    And the limit is 4

  Scenario: B069.4 A run ramps up one slot per clean episode
    Given a backend with 6 slots that starts at 2
    When 3 episodes finish with no throttled call
    Then the limit is 5
    When 3 more episodes finish with no throttled call
    Then the limit is 6

  Scenario: B069.5 Sustained throttling halves the slots
    Given a backend with 8 slots that starts at 8, a throttle ceiling of 0.2 and a window of 2
    When an episode finishes with 3 of its 10 calls throttled
    And an episode finishes with 3 of its 10 calls throttled
    Then the limit is 4
    And the throttle window is empty

  Scenario: B069.5 The slots never fall below one
    Given a backend with 2 slots that starts at 1, a throttle ceiling of 0.2 and a window of 1
    When an episode finishes with 10 of its 10 calls throttled
    Then the limit is 1

  Scenario: B069.5 Sporadic throttling does not halve the slots
    Given a backend with 8 slots that starts at 8, a throttle ceiling of 0.2 and a window of 4
    When 4 episodes finish with 1 of their 20 calls throttled
    Then the limit is 8

  Scenario Outline: B069.6 A throttled call waits a truncated exponential backoff
    Given a backoff with base 1, factor 2, cap 8 and jitter 0
    When the wait before retry <retry> is computed
    Then it is <seconds> seconds

    Examples:
      | retry | seconds |
      | 1     | 1       |
      | 2     | 2       |
      | 3     | 4       |
      | 4     | 8       |
      | 5     | 8       |

  Scenario: B069.6 Jitter never lifts a wait above the cap
    Given a backoff with base 1, factor 2, cap 8 and jitter 3
    When the wait before retry 4 is computed with the largest draw
    Then it is 8 seconds

  Scenario: B069.2 A backend without pacing runs one episode at a time
    Given a backend without pacing
    When its slots are opened
    Then the limit is 1 and it never grows
