Feature: The lab agent chooses the next move
  Before each move of a loop control asks the lab agent, in a fresh run of a few iterations,
  for the next move, its arguments and its reason. It decides from what is in hand: its goals,
  its strategy, where the experiment is, the experiment run's moves so far, the records in
  hand and the moves control computed as legal now. It may read the record and the memory
  banks, and it does not diagnose. It holds no tool that makes a move: it proposes one by
  calling the move's tool, the proposal is checked when it is made, and control checks and
  makes the accepted one after the run. A refused proposal can be corrected in the same run.
  The models are scripted and the servers in-process. Design note 159, "How steps 4 and 5 are
  built"; design note 160, stage C.

  Scenario Outline: B160.62 A run whose proposals were all refused answers an error and no move
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent scripted to propose the move "<move>" and end its run
    When the lab agent is asked
    Then the lab answer's error is "the lab agent proposed no move that was accepted: 1 refused"
    And the lab answer's refused proposals are "<move>: the move '<move>' is not one that is legal now: review, plan, end_experiment_run, stop"
    And the lab answer holds no move

    Examples:
      | move     |
      | run_loop |
      | trial    |

  Scenario: B160.62 A run that proposes nothing answers an error and no move
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent scripted to end its run with no proposal
    When the lab agent is asked
    Then the lab answer's error is "the lab agent proposed no move that was accepted"
    And the lab answer holds no move

  Scenario: B160.62 A lab agent that fails answers an error and no move
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent whose model cannot be reached
    When the lab agent is asked
    Then the lab answer's error names the failure
    And the lab answer holds no move
    And no session is open afterwards

  Scenario: B160.63 The lab agent holds the tools that read and those of its lab server, and none that writes or makes a move
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And the ask lists a memory server with its five tools, a server "lab" that lists "verify" beside its eighteen, and a server "moves" with the tool "run_loop"
    And a lab agent scripted to call "lab_verify", "moves_run_loop" and "memory_remember", then propose the move "plan"
    When the lab agent is asked
    Then the agent's tools of the servers are "memory_read" and the eighteen "lab_" tools
    And the agent's code was told none of the three exists
    And no server was asked to write or to make a move
    And the lab answer's move is "plan" with the diagnosis as its argument and the agent's reason
    And the service gives the lab agent no tool of its own choosing

  Scenario: B159.84 Nothing the lab agent is sent is built from anything but the ask
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    Then the lab agent's inputs are built from the ask alone
    And no field of the ask is for a held-out or a sealed task

  Scenario: B160.64 A session is open while the agent runs and closed when the run ends
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent scripted to propose the move "plan" for the diagnosis in hand and end its run
    When the lab agent is asked twice
    Then a session was open during each run, with an id of 32 hexadecimal characters
    And the two ids differ
    And no session is open afterwards
    And the sessions keep nothing but what is in memory

  Scenario: B160.65 With a lab server in its ask the agent holds the twelve tools from it, bound to its session
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And the ask's servers hold "lab"
    And a lab agent scripted to read the state, propose the move "plan" for the diagnosis in hand and end its run
    When the lab agent is asked
    Then the agent's lab tools are the twelve, from the server, and none shows a "session" argument
    And every call the server received carried the run's session id, which no prompt holds
    And the state reached the agent as the value the function answers
    And the lab answer's move is "plan" with the diagnosis as its argument and the agent's reason
    And the lab answer has no error

  Scenario: B160.65 Without a lab server the agent holds the same twelve tools in the process
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent scripted to read the state, propose the move "plan" for the diagnosis in hand and end its run
    When the lab agent is asked
    Then the agent's lab tools are the twelve, from the process, described and taking what the server's do
    And the state reached the agent as the value the function answers
    And the lab answer's move is "plan" with the diagnosis as its argument and the agent's reason

  Scenario: B160.66 The lab agent reads its bank, corrects a refused proposal and its second is the answer
    Given a lab ask that holds a loop's state
    And the ask lists a memory server whose address names the tool "read"
    And a lab agent scripted to read its bank, propose a run_loop the state refuses, read the refusal and propose the plan
    When the lab agent is asked
    Then the lab answer has no error
    And the lab answer's move is "plan" with the diagnosis as its argument and the agent's reason
    And the lab answer's refused proposals are "run_loop: the trial did not favour the change set cccccccccccc"
    And the agent's second step was shown "refused: the trial did not favour the change set cccccccccccc"
    And the lab answer reports 3 iterations and its usage
    And the memory server was asked to read the bank "lab_agent"

  Scenario: B160.67 An accepted proposal stands when the run fails after it
    Given a lab ask that holds a loop's state
    And a lab agent scripted to propose the plan, whose model then cannot be reached
    When the lab agent is asked
    Then the lab answer's move is "plan" with the diagnosis as its argument and the agent's reason
    And the lab answer's error names the failure

  Scenario: B159.90 The contract holds the goals, the strategy, the position, the moves, the records and the legal moves
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    And a lab agent scripted to propose the move "stop" and end its run
    When the lab agent is asked
    Then the agent was given one input, the contract
    And the contract holds the goals in their order and the strategy with its version
    And the contract holds the position, the moves so far and the records with their ids
    And the contract lists each legal move with its arguments and what it does
    And the contract says nothing of a refused move

  Scenario: B159.90 A first move of an experiment run with no strategy written says so
    Given a lab ask with no strategy and no move so far
    Then the contract reads "None is written yet." for the strategy and "None yet." for the moves

  Scenario: B159.90 Asked again, the lab agent is told why its move was refused
    Given a lab ask whose previous move was refused because "run_loop: the change set has no trial that favoured it"
    And a lab agent scripted to propose the move "stop" and end its run
    When the lab agent is asked
    Then the contract says "Your previous move was refused: run_loop: the change set has no trial that favoured it."

  Scenario: B160.68 The lab agent is told to decide from what is in hand, not to diagnose, and to propose with a tool
    Given the lab agent's instructions
    Then they say to decide from what is in hand
    And they say it may read the record and the memory banks
    And they say it does not diagnose and makes no move itself
    And they say to propose a move with its tool, to correct a refused proposal in the same run, and to end the run once one is accepted
    And the signature's one output is "account"

  Scenario: B159.90 The service answers a lab ask as control posts it
    Given a lab ask whose legal moves are "review, plan, end_experiment_run, stop"
    When control's lab ask with the two models and the caps is posted to "/lab"
    Then the answer is 200 and is what the lab agent's run returned

  Scenario: B160.70 The service reads a lab ask that holds the loop's state and what a diagnosis posts
    Given a lab ask that holds a loop's state and what control posts with a diagnosis
    When control's lab ask with the two models and the caps is posted to "/lab"
    Then the answer is 200 and is what the lab agent's run returned
