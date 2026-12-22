Feature: The lab agent's port on the stack
  What steps 4 and 5 add to the harness's port, answered by the stack: the lab agent and a
  review through the one way of running an agent (admitted, tagged with a work that carries
  the move's number), the lab agent's own address of the memory server, a change set asked
  for from a diagnosis, the strategy's parts, and control's own entries written through the
  memory server. Design note 159, steps 4 and 5 (B159.82, B159.86, B159.90, B159.92, B159.93,
  B159.95, B159.97, B159.98). Offline: the journey fakes, a learn service that records what
  it is asked.

  Background:
    Given the stack executor of a harness experiment on fake services, with Dev's survey of tasks 0 and 5 played
    And the experiment's spec names a lab agent

  Scenario: B159.86 The lab agent alone is given the address that serves its bank
    Then the lab agent is given interactions, traces, metrics and memory at the lab agent's address with read alone
    And no other agent is given the lab agent's address
    And the lab agent's address is the environment's when it names it

  Scenario: B159.90 The lab agent's ask holds the ask's fields and nothing else
    When the lab agent is asked for move 3 of loop 2
    Then the learn service was asked at "/lab" with a body that is a lab agent's ask
    And the body holds the goals, the strategy, the position, the moves, the records, the legal moves and the bank
    And the lab agent's caps are the spec's, 6 iterations
    And the agent's models send the tag of the work "lab-2-m3"
    And the answer is the move the service returned, with its arguments, its reason and what its run used

  Scenario: B159.82 A lab agent's error is an answer with no move
    Given a learn service whose lab agent answers an error and nothing else
    When the lab agent is asked for move 3 of loop 2
    Then the answer holds the error and no move

  Scenario: B159.82 A lab agent that is not admitted is asked nothing
    Given a meter that admits no agent
    When the lab agent is asked for move 3 of loop 2
    Then the answer's error starts with "not admitted" and the learn service was asked nothing

  Scenario: B159.92 A review is asked of the diagnostic agent in a run of its own
    When a review of a diagnosis is asked for at move 4 of loop 2
    Then the learn service was asked at "/review" with a body that is a review's ask
    And the review's servers and caps are the diagnostic agent's
    And the agent's models send the tag of the work "review-2-m4"
    And the answer is the review the service returned

  Scenario: B159.93 A change set from a diagnosis is asked for with no plan and the lines to start from
    When the performance agent is asked for a change set from the diagnosis at move 5
    Then the learn service was asked at "/implement" with no plan and the lines to start from
    And the agent's models send the tag of the work "implement-1-m5"

  Scenario: B159.97 Each agent's ask carries its part of the strategy, and none when it is blank
    When the diagnostic, the performance and the tracker agent are asked with a part of the strategy
    Then each body holds its part
    And a body asked with no part holds no strategy

  Scenario: B159.98 The tracker's ask at an experiment run's end names no diagnosis
    When the tracker agent is asked at the end of experiment run 2, at move 9
    Then the learn service was asked at "/track" for experiment run 2 with no diagnosis
    And the agent's models send the tag of the work "track-1-m9"

  Scenario: B159.95 The index is stamped with the experiment run
    When the loop's index is asked for in experiment run 2
    Then the memory server's index was called at the writing address with experiment run 2

  Scenario: B159.98 Control's entry is written with remember at the writing address
    When control writes an experiment run's entry
    Then the memory server's remember was called at the writing address with the bank, the entry, the content and what it is about
    And the entry is the one written, at the version the server acknowledged

  Scenario: B159.97 An entry the bank holds is written as its new version
    Given a memory server whose bank holds the entry
    When control writes the strategy's entry
    Then the memory server's remember was refused and its edit was called
    And the entry is the one written, at the version the server acknowledged

  Scenario: B159.98 A memory server that does not answer is said, and nothing is written
    Given a memory server that does not answer
    When control writes an experiment run's entry
    Then the answer holds no entry and says the memory server did not write it
