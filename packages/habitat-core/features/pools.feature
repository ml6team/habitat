Feature: Four splits and the pools held-out tasks are drawn from
  A department's tasks are split into train, selection (recorded as `validation`), held-out
  evaluation and sealed. A pool serves held-out tasks beyond a department's catalogue, and a
  draw from it is fixed before any run: stratified by case type, cut into blocks in a seeded
  order, and digested so every result can name it. Pure functions on catalogues and listings
  built in the test. Design note 104.

  Scenario: B104.3 A pool naming a department the workspace lacks is refused
    Given a pools file with the pool "billing-full" for the department "billing"
    When the pools are loaded against departments retail and telecom
    Then they are refused naming the pool "billing-full" and the department "billing"

  Scenario: B104.3 A pool that would serve a catalogue task is refused
    Given the pool "telecom-full" that excludes the catalogue
    And a listing that holds the catalogue task "t-base-1"
    When the pool's listing is checked against the catalogue
    Then it is refused naming the task "t-base-1"

  Scenario: B104.4 Evaluation tasks come from the train pool after the selection tasks
    Given a department "retail" with 74 train-native tasks and 40 test-native tasks
    And a split policy with a selection fraction of 0.2 and an evaluation count of 15 for "retail"
    When the splits are drawn
    Then retail has 44 train, 15 selection, 15 evaluation and 40 sealed tasks
    And no task is in two splits
    And the selection tasks are the ones drawn without an evaluation count

  Scenario: B104.4 A department without an evaluation count has none
    Given a department "airline" with 30 train-native tasks and 20 test-native tasks
    And a split policy with a selection fraction of 0.2 and an evaluation count of 15 for "retail"
    When the splits are drawn
    Then airline has no evaluation tasks

  Scenario Outline: B104.4 An evaluation count that leaves no train task, or is zero, is refused
    Given a department "retail" with 74 train-native tasks and 40 test-native tasks
    And a split policy with a selection fraction of 0.2 and an evaluation count of <count> for "retail"
    When the splits are drawn
    Then the draw is refused naming "retail"

    Examples:
      | count |
      | 0     |
      | 59    |

  Scenario: B104.5 A split lock drawn before evaluation splits loads with its digest
    Given the split lock of the reference workspace as committed before this note
    When it is loaded and digested
    Then it loads, no department has evaluation tasks, and its digest is unchanged

  Scenario: B104.6 A draw is stratified by case type and cut into seeded blocks
    Given a pool listing of 1984 "mms_issue", 254 "mobile_data_issue" and 47 "service_issue" tasks
    When 200 tasks are drawn in blocks of 10 with seed 7
    Then the draw holds 174 "mms_issue", 22 "mobile_data_issue" and 4 "service_issue" tasks
    And it is cut into 20 blocks of 10
    And no task appears twice

  Scenario: B104.6 The same listing and spec give the same draw, in any order of the listing
    Given a pool listing of 1984 "mms_issue", 254 "mobile_data_issue" and 47 "service_issue" tasks
    When 200 tasks are drawn in blocks of 10 with seed 7, once from the listing and once from it reversed
    Then both draws have the same blocks and the same digest
    And a draw with seed 8 has another digest

  Scenario: B104.8 A result names the split lock's digest and its draw's digest
    Given a split lock and a draw from a pool
    When a result is stamped with them
    Then it names the split lock's digest and the draw's digest
