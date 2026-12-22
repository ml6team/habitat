Feature: The stack's runs of the processes and an agent's canaries
  The stack executor plays a layout's journeys with a configuration that names every agent's
  pieces, each visit by its store's agent or team, and records each visit with its grade and
  located failure; an agent's canaries are its writes the grader's judge classes as expected.
  Design note 143, on fake services.

  Scenario: B143.9 A run of the processes plays every journey of the layout with each agent's own pieces
    Given the stack executor of a scenarios experiment on fake services
    When every scenario of the layout is played once with the agents' pieces
    Then every journey of the layout was played, each visit at its store
    And the Shop's visits were played by its team, its front desk first, each seat on its own context
    And each visit's record names its run, its grade and its seconds

  Scenario: B143.10 A configuration changed for one agent plays that agent's new pieces only
    Given the stack executor of a scenarios experiment on fake services
    When every scenario is played with Dev's model option changed
    Then Dev's visits ran on that option and every other agent's on its own route

  Scenario: B143.13 An agent's canaries are its writes the judge classes as expected
    Given the stack executor of a scenarios experiment on fake services
    And a run of the processes in which Dev made one expected write and one wrong one
    When Dev's canaries are read
    Then its canary is the expected write, at its action, and the wrong one is not a canary

  Scenario: B144.37 A failed visit's turns before its located decision are read from its archive
    Given the stack executor of a scenarios experiment on fake services
    And a run of the processes in which Dev made one expected write and one wrong one
    When Dev's visit, failed at its second write, is read for the planner
    Then its turns before that decision are the greeting, the customer's message, the first write and its result

  Scenario: B144.12 An agent's canaries come from its start first, then the experiment's earlier runs of the processes
    Given the stack executor of a scenarios experiment on fake services
    And a run of the processes in which Dev made one expected write and one wrong one
    And a later learning loop whose start Dev played with the expected write alone
    When the later loop reads Dev's canaries from its start
    Then its start's canaries come first, then the earlier run's, each naming the run whose episode it asks at
    And a start copied from the earlier run asks each of its decisions once

  Scenario: B144.12 Canaries come from this experiment's baseline condition, never an older version's
    Given the stack executor of a scenarios experiment on fake services
    And two versions of its baseline condition measured, each with its run of the processes
    When the experiment's earlier runs of the processes are read for canaries
    Then only the newest version's run is read, the one this experiment's first loop started from

  Scenario: B143.21 The organisation lists every scenario of the layout with its visits in order
    Given the stack executor of a scenarios experiment on fake services
    When the organisation is read
    Then the organisation lists the shopping trip, the cancelled trip and travel abroad with their visits in order

  Scenario: B154.15 A journey cut between two visits is played again from its first visit
    Given the stack executor of a scenarios experiment on fake services
    And a run of the processes that stopped when one journey failed at its second visit, the other completed
    When the run of the processes is played again under the same work
    Then the cut journey was played again from its first visit

  Scenario: B154.12 A resumed run of the processes plays only the journeys it had not finished
    Given the stack executor of a scenarios experiment on fake services
    And a run of the processes that stopped when one journey failed at its second visit, the other completed
    When the run of the processes is played again under the same work
    Then only the cut journey was played again
    And the record lists every journey of the layout in its order, the completed one's visits from before

  Scenario: B157.24 The experiment's replays and runs of the processes clear plugins as its screen does
    Given the stack executor of a scenarios experiment on fake services
    And every episode the executor asks for is watched
    When every scenario of the layout is played once with the agents' pieces
    And Dev's first visit is replayed twice with the same configuration
    Then every episode was asked for in the experiment's quarantined run, as the screen's are

  Scenario: B158.7 A survey's tasks are the store's train tasks less the evaluation layout's and any outside the lock's train split
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    When Dev's survey tasks are read and drawn
    Then the survey plays tasks 0 and 5, leaving out the evaluation layout's task 7 and task 9

  Scenario: B158.8 A survey plays each task alone, and a resumed survey plays only the tasks it lacks
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    When Dev's survey plays tasks 0 and 5
    And Dev's survey is played again under the same work with tasks 0, 5 and 7
    Then each of tasks 0, 5 and 7 was played once at the Airline by Dev, alone and with no journey
    And the survey's record lists tasks 0, 5 and 7 in that order, from this run

  Scenario: B158.6 The leak list's texts are the learning tasks' records, its allowed text the department's policy and tools
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    And a survey task whose customer names reservation ZFA04Y from DFW and whose tool returns 250.00
    When Dev's survey plays tasks 0 and 5
    And the leak texts of its visit at task 0 are read
    Then the texts hold the customer's message, the tool call's arguments and the tool's result
    And the allowed text holds the department's policy and its tools' schemas
    And the leak list holds ZFA04Y, DFW and 250.00

  Scenario: B158.24 A survey task and a journey's visit are replayed in one pool, the survey's with no journey
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    When every scenario of the layout is played once with the agents' pieces
    And Dev's survey plays tasks 0 and 5
    And Dev's journey visit and its survey task 0 are replayed twice each with two configurations
    Then each configuration has two replays of each target, in the targets' order
    And the survey task's replays were opened with no journey and empty notes, the journey visit's with its journey

  Scenario: B159.7 Replays graded under a work before are kept, and only the lacking ones are played
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    When Dev's survey plays tasks 0 and 5
    And Dev's survey task 0 is replayed once with two configurations under one work
    And it is replayed twice with the same configurations under the same work
    Then the second round opened only each configuration's second replay
    And each configuration's first replay is the visit graded in the first round
    And replayed under another work, every replay is played

  # Design note 161 (D16): the model servers went away in the middle of a trial's replays.

  Scenario: B161.9 Replays stopped because the models went away lose nothing and replay nothing twice
    Given the stack executor of a scenarios experiment on fake services
    And the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train
    When Dev's survey plays tasks 0 and 5
    And Dev's survey task 0 is replayed once with two configurations under one work
    And the customer's model goes away and it is replayed twice under the same work
    Then the replays stop with a models-away failure after their retries, and nothing more is graded
    When the models answer again and it is replayed twice under the same work
    Then the second round opened only each configuration's second replay
    And each configuration's first replay is the visit graded in the first round

  Scenario: B159.46 On a store without partitions the stack assigns none and reads none
    Given the stack executor of a scenarios experiment on fake services
    When the Airline's partitions are assigned and read
    Then nothing was assigned, and the Airline's tasks have no partition

  Scenario: B159.48 The stack reads what each other experiment's first learning loop measured, the newest first
    Given the stack executor of a scenarios experiment on fake services
    And the record holds the first and the second loop of an older experiment, the first loop of a newer one, a run of no experiment, and this run, each with a reference
    When the record's measurements are read
    Then they are the newer experiment's first loop's and then the older experiment's first loop's, each with its start's configuration and source
    And neither a later loop, a run of no experiment nor this run is among them

  # Design note 162, "The reference a check recorded is read by the next experiment".

  Scenario: B162.25 The reference a later loop's check recorded is read as its experiment's
    Given the stack executor of a scenarios experiment on fake services
    And the record holds the first loop of an older experiment with a reference of two plays, and its second loop with a check begun and a reference of five plays
    When the record's measurements are read
    Then the older experiment's measurements are its first loop's, with the reference of five plays, read from its second loop

  Scenario: B162.26 A later loop that began no check is not read for its reference
    Given the stack executor of a scenarios experiment on fake services
    And the record holds the first loop of an older experiment with a reference of two plays, and its second loop with no check and a reference of five plays
    When the record's measurements are read
    Then the older experiment's measurements are its first loop's, with the reference of two plays, read from its first loop
