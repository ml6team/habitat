Feature: A visitor takes the customer's seat on the live floor
  The live server adds one narrow write path: the visit API. The engine seats the visit like
  any case, the agent runs through the rollout worker, the visitor's messages reach the env
  runtime's human seat, and the grader grades the episode. Design note 034.

  Scenario: B034.1 Replay has no visit routes
    Given the sample run served in replay mode
    When a visit is requested
    Then it is refused and the log is unchanged

  Scenario Outline: B034.2 A visit message that breaks a guard is refused
    Given the live floor with fake services and a seated retail visit
    When the visitor sends a message <problem>
    Then it is refused and the agent sees nothing new

    Examples:
      | problem                          |
      | without the visit token          |
      | with another visit's token       |
      | as a form post                   |
      | of 1001 characters               |
      | one second after the last        |
      | after thirty messages            |

  Scenario Outline: B034.3 A visit that may not start is refused before anything is queued
    Given the live floor with fake services
    When a visit is requested for <request>
    Then it is refused and no case is queued

    Examples:
      | request                                  |
      | a sealed retail task                     |
      | a validation retail task                 |
      | retail while another retail visit is on  |

  Scenario: B034.5 A visitor is seated before older cases
    Given the live floor with fake services and two retail cases waiting
    When a visit is requested for a retail train task
    Then the visit's case starts before both waiting cases
    And TaskQueued and EpisodeStarted carry the visit's id

  Scenario: B034.6 A visit is graded like any episode
    Given the live floor with fake services and a seated retail visit
    When the visitor says hello and then ends the conversation
    Then the env runtime's human seat received both messages
    And the episode was graded by the grader
    And the visit's status shows the outcome, the checks and the trajectory digest

  Scenario: B034.7 Concurrent episodes keep one hash chain
    Given the live floor with fake services and concurrency 2
    When two episodes finish at the same moment
    Then the log has no problems and no gap in its sequence

  Scenario: B034.8 A silent visitor times out
    Given the live floor with fake services, a seated retail visit and a timeout of one second
    When the visitor says nothing for two seconds
    Then the visit ends as counterpart_timeout and the episode is graded

  Scenario: B034.9 A visitor who leaves the queue withdraws the case
    Given the live floor with fake services and a retail visit still waiting
    When the visitor ends the visit
    Then TaskWithdrawn removes the case from the retail queue
