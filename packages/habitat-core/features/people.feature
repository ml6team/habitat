Feature: Work that goes to a person raises a request, and every answer goes through one door
  The constitution's routing rules say what goes to a person, how much of each agent's
  work is sampled for review, and which routes a simulated person may answer. Requests are
  raised by a pure fold of the log; answers are turned into events by one pure function,
  whoever answers. Design note 061.

  Scenario: B061.1 Simulated people may never approve plugins
    When a routing file letting simulated people answer the plugins route is loaded
    Then it is refused naming "plugins"

  Scenario: B061.2 The scripted person leaves alone what only a real person may answer
    Given a run with a supervised recommendation for "ava"
    And the routing lets only real people answer the gate
    And the due requests are raised
    When the scripted person answers approvals on the gate
    Then it answers nothing
    And it reports the decision's request skipped

  Scenario: B061.3 A closed request takes no answer
    Given a run with a supervised recommendation for "ava"
    And the due requests are raised
    And a person approved the decision through its request
    When a person declines through the same request
    Then the answer is refused as closed

  Scenario: B061.4 An answer must fit its request's subject
    Given a run with a supervised recommendation for "ava"
    And the due requests are raised
    When a person answers the decision's request with a review
    Then the answer is refused because it does not fit

  Scenario: B061.5 Only a real person approves a plugin
    Given a run with a plugin that passed its suite and is not approved
    And the due requests are raised
    When a simulated person approves the plugin through its request
    Then the answer is refused naming a real person

  Scenario: B061.6 A decision whose incumbent changed is withdrawn, and cannot be answered
    Given a run with a supervised recommendation for "ava"
    And the due requests are raised
    And another candidate was promoted for "ava" on the same layer since
    When the due requests are folded
    Then a withdrawal of the decision's request is due
    And answering the decision's request is refused

  Scenario: B061.8 Each place where work goes to a person raises its request
    Given a run with a handed-off case, a handed-off episode, a supervised recommendation, a hold, an autonomous promotion, a passing plugin and a tamper alarm
    When the due requests are folded
    Then these requests are due:
      | route       | loop | purpose      | reason           | subject  |
      | review_desk | in   | intervention | handoff          | case     |
      | review_desk | in   | intervention | handoff          | episode  |
      | gate        | in   | decision     | supervised_gate  | decision |
      | gate        | in   | decision     | guard_hold       | decision |
      | gate        | on   | verification | promotion_review | promotion |
      | plugins     | in   | decision     | plugin_approval  | plugin   |
      | alarms      | on   | intervention | alarm            | alarm    |
    And each names the routing's answerers for its route

  Scenario: B061.8 A route the routing turns off raises nothing
    Given a run with a handed-off case for "ava"
    And the routing sends no handoffs to the review desk
    When the due requests are folded
    Then no request is due

  Scenario: B061.9 Sampled reviews are drawn by the episode's id
    Given a run with 200 graded train episodes for "ava", one of them handed off
    And the routing samples 10% of "ava"'s episodes for review
    When the due requests are folded
    Then every sampled episode is one the hash of its id draws below 10%
    And the handed-off episode is not sampled

  Scenario Outline: B061.10 Each answer that fits records the event its subject needs, naming the request
    Given a run with <subject>
    And the due requests are raised
    When a person answers its request with <answer>
    Then the log gains <event> naming the request and checks clean

    Examples:
      | subject                              | answer           | event               |
      | a supervised recommendation for "ava" | an approval      | ArtefactPromoted    |
      | a supervised recommendation for "ava" | a decline        | PromotionDeclined   |
      | a handed-off case for "ava"          | a review "ok"    | EpisodeReviewed     |
      | an autonomous promotion for "ava"    | keeping it       | RequestAcknowledged |
      | an autonomous promotion for "ava"    | a rollback       | RolledBack          |
      | a tamper alarm for "ava"             | an acknowledgement | RequestAcknowledged |
      | a plugin that passed its suite and is not approved | a plugin approval | PluginApproved |

  Scenario: B061.11 Approving a waiting decision names its open request
    Given a run with a supervised recommendation for "ava"
    And the due requests are raised
    When a person approves the latest waiting decision of "ava"
    Then the promotion names the decision's request

  Scenario: B061.12 A reviewed case leaves the review desk
    Given a run with a handed-off case for "ava"
    And the due requests are raised
    When a person answers its request with a review "ok"
    Then the floor's review desk holds no case file

  Scenario: B061.14 A person may review an episode no request asked about
    Given a run with a graded train episode for "ava"
    When a person reviews the episode as "rework"
    Then the review names no request and the log checks clean
