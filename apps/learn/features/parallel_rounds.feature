Feature: A learner round plays a minibatch's episodes at once where the backends allow it
  A round's episodes go through control's job API, which paces them per backend. On a paced
  workstation backend a minibatch's episodes play at the same time; with one slot (Ollama) they
  play one after another, as before. Design note 130 §9.

  Scenario: B130.13 Without leave, a round plays its episodes one after another
    Given a job client that counts the episodes in flight
    When an adapter allowing 1 episode at once evaluates train tasks "1", "2" and "3"
    Then at most 1 episode was in flight
    And the scores come back in the batch's order

  Scenario: B130.13 A minibatch's episodes play at the same time when the round allows it
    Given a job client that counts the episodes in flight
    When an adapter allowing 3 episodes at once evaluates train tasks "1", "2" and "3"
    Then 3 episodes were in flight together
    And the scores come back in the batch's order
    And the ledger and the log hold the episodes in the batch's order

  Scenario: B130.14 The harness evaluator keeps its count and its ledger under concurrent episodes
    Given a job client that counts the episodes in flight
    When a harness evaluator scores train tasks "1", "2", "3" and "4" from 4 threads at once
    Then it counted 4 episodes and its ledger holds 4 costs
