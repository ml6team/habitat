Feature: Each agent's versions, the agents landing page, and a loop's record per learning loop
  The Agent page lists an agent's versions: the configuration in effect between two adoptions,
  version 1 the baseline condition's and one more per loop that adopted a change for it. The
  landing page lists every agent with its version now. A loop row says whether it is the final
  checkpoint and carries its finding in words; the requests of a named run are served.
  Design note 153.

  Scenario: B153.13 An agent's versions are listed newest first, one per adopting loop
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then it has three versions, newest first: from loop 3, from loop 1, and the baseline condition's
    And the newest is current and the others are not
    And each version a loop made names its adopted changes and their evidence in words
    And each version a loop made counts the agent's visits before and after it
    And the change loop 4 tried and refused is listed under the newest version
    And the baseline condition's version names no loop, no change and no evidence

  Scenario: B153.13 A version's context lines added and removed are its instructions' difference
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then the version from loop 1 adds the lines its adopted instructions added
    And no line is both added and removed by one version

  Scenario: B153.11 The landing page lists every agent with its version now
    Given the recorded experiment with four learning loops
    When the agents of the experiment are asked
    Then every agent the experiment's runs name is listed once, with its department
    And the agent the first and third loops changed is at version 3, its latest change from loop 3
    And an agent no loop changed is at version 1 with no latest change
    And each agent counts its visits in the latest run of the processes and at the baseline condition
    When the agents of an experiment that is not on record are asked
    Then the answer is 404

  Scenario: B153.14 A model settled and kept is the memory's option in effect
    Given a learning loop whose memory settled the agent's model and kept it
    When its agent's model is read
    Then it is the memory's option in effect

  Scenario: B153.5 The run that recorded the chain's stop is the final checkpoint
    Given the recorded experiment with four learning loops
    Then no loop row is the final checkpoint, and each finished loop carries its finding
    Given the same record with a last run that recorded the chain's stop and finished no loop
    Then that run's row is the final checkpoint

  Scenario: B153.16 The requests of a named run are served
    Given the recorded experiment with four learning loops
    When the requests of the baseline condition's run are asked
    Then they are that run's requests to a person, whatever run is followed

  Scenario: B154.13 The Experiment page names the baseline version its loops kept after the rollout changed
    Given the recorded experiment with four learning loops
    Then the baseline condition names no version kept
    Given the same record with a loop that kept version 3 after the rollout changed
    Then the baseline condition names version 3 kept and the episode code as changed

  Scenario: B154.2 With a final checkpoint and no starting one, the headline has no starting count
    Given the recorded experiment with four learning loops
    And the same record with a final checkpoint in its last run and no starting checkpoint
    Then the headline has the final checkpoint's count and no starting one

  Scenario: B154.2 The headline names both checkpoints' counts, and the final checkpoint's row has no verdict
    Given the recorded experiment with four learning loops
    And the same record with a starting checkpoint in its first loop and a final checkpoint in a run that recorded the chain's stop
    Then the headline names the starting and the final checkpoint's counts
    And the experiment carries the starting checkpoint's marks
    And the final checkpoint's row has no verdict

  Scenario: B154.9 A change adopted by the efficiency rule is named "as right and faster" and counted apart
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then each change adopted by the efficiency rule says "as right and faster", and no other change does
    And the headline counts the changes that made an agent more right apart from those that made one faster

  Scenario: B154.20 The headline says it learned only when a change made an agent more right
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then the headline's "learned" holds only with a change adopted by the quality rule and more steps ending right

  Scenario: B154.3 A run of the processes played three times reads as its median with its range
    Given the recorded experiment with four learning loops
    And the same record with two more plays of every run of the processes, one step fewer right in one and one more in the other
    When the experiment is asked
    Then the baseline condition's marks carry three plays' counts and their median
    And each loop's old and new way carry their plays

  Scenario: B154.4 Overlapping ranges are never read as better
    Then a tally of 3 to 5 against 2 to 4 is within the range, and 5 to 6 against 2 to 4 is up

  # Design note 155 §4, §5.

  Scenario: B155.8 The headline says when the two checkpoints' plays overlap
    Given the recorded experiment with four learning loops
    And the same record with a starting and a final checkpoint each played three times, their ranges overlapping
    Then the headline carries the starting checkpoint's plays and says the checkpoints are within each other's range
    And the starting checkpoint's marks carry its three plays

  Scenario: B155.9 A change adopted with no win at a failure point is named "better at a canary" and counted apart
    Given the recorded experiment with four learning loops
    And the same record with a change adopted by the quality rule that won only at canaries
    Then that change says "better at a canary, no failure point", and no other change does
    And the headline counts it apart from the changes that made an agent more right

  # Design note 157 §5.

  Scenario: B157.20 Each visit of the checkpoints carries its passes with a Wilson interval and its verdict
    Given the recorded experiment with four learning loops
    And the same record with both checkpoints played five times, one visit failing in every starting play and passing in every final one
    Then the experiment carries a row per visit both checkpoints played, in the starting checkpoint's order
    And that visit passed 0 of 5 before and 5 of 5 after, each with its Wilson 95% interval, and reads fixed
    And every other visit reads unchanged
    And the headline carries the final checkpoint's plays

  Scenario: B157.21 Learning shows only at a visit fixed with none broken
    Given the recorded experiment with four learning loops
    And the same record with both checkpoints played five times, one visit failing in every starting play and passing in every final one
    Then learning shows at that visit and at no other
    Given the same record with both checkpoints played five times, one visit fixed and another passing in every starting play and failing in every final one
    Then learning shows at no visit, and the headline does not say it learned
