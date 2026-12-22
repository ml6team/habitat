Feature: An agent's adapter runs in the sandbox, a batch of groups at a time
  The loader never runs an agent's adapter in its own process. It sends the adapter's source
  with a batch of groups to the sandbox's `adapter` entry point at `HABITAT_SANDBOX_URL`, where
  each batch has a fresh interpreter. A shipped adapter runs in the loader's process.
  Design note 163 §6 and §8.

  Scenario: Groups go to the sandbox in batches of at most the batch's records
    Given an agent's adapter and five groups of 3 records each
    When the sandbox runner runs it with batches of 6 records
    Then the sandbox was called 3 times, with 2, 2 and 1 groups
    And the answers are the five groups' in their order

  Scenario: A batch the sandbox ends on its wall clock is sent again one group at a time
    Given an agent's adapter and three groups, the second of which never ends
    When the sandbox runner runs it with batches of 9 records
    Then the group "g-2" is over the limit "cpu" and the others have their items

  Scenario: A violation in any batch ends the run with the violation and no answers
    Given an agent's adapter the sandbox ends as a violation on the second batch
    When the sandbox runner runs it with batches of 3 records
    Then the run holds the violation and no answers

  Scenario: An agent's adapter with no sandbox to run it is refused
    Given an agent's adapter and five groups of 3 records each
    When the loader's runner is chosen with no sandbox address
    Then running it is refused: an agent's adapter runs only in the sandbox
    And a shipped adapter still runs in the loader's process
