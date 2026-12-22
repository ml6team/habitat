Feature: Control tags every model call, admits work on the meter, and records what the meter read
  Every model endpoint control hands out carries the meter tag of the run and the work it is
  for. Before a panel episode, a round's episode or a reflection call starts, control admits
  it against the run's cap on the meter's reading. A step's spend and a run's total are the
  meter's, so failed episodes and interrupted reflection are on record. The services are
  fakes and the usage stream is written by the test: no model is called. Design note 103.

  Scenario: B103.1 Every model endpoint control hands out carries the meter tag
    Given a layers run "exp-layers-retail-layers-s0"
    When control builds the endpoints of panel episode "ep1", of round "lab-s0-3-prompt"'s reflection and of a customer simulator for "ep1"
    Then the agent's and the customer's endpoints send the tag "exp-layers-retail-layers-s0/panel/ep1"
    And the reflection endpoint sends the tag "exp-layers-retail-layers-s0/lab-s0-3-prompt/-"
    And each endpoint keeps the headers it already sent

  Scenario: B103.1 An untagged call the gateway answered during a budgeted run is a defect
    Given a budgeted layers run
    And the usage stream gains an untagged model call of role "judge.quality" that the gateway answered
    When the run next admits work
    Then the run is interrupted for a defect naming the role "judge.quality"
    And no further work starts

  Scenario: B103.1 An untagged call the gateway refused is reported, not a defect
    Given a budgeted layers run
    And the usage stream gains an untagged model call that the gateway refused with 403
    When the run next admits work
    Then the work is admitted
    And the run's report names 1 refused unattributed call

  Scenario: B103.1 The sealed judges carry the measurement's tag and the simulated person the episode's
    Given a layers run "exp-layers-retail-layers-s0" with judging and the simulated person on
    When control builds the sealed measurement's request and the simulated person asks about panel episode "ep1"
    Then the judges' endpoints send the tag "exp-layers-retail-layers-s0/measure/-"
    And the simulated person's call sends the tag "exp-layers-retail-layers-s0/panel/ep1"

  Scenario: B103.5 A simulated person's call that meets a spent budget interrupts the run
    Given a layers run with the simulated person on
    And a simulated person's model call that the gateway answers 429 with the budget marker
    When the person answers the episode's request
    Then the call was not retried
    And the attempt is recorded as "gateway_budget" and no answer is
    And the run's next episode is refused with "gateway_budget" naming the person's role

  Scenario: B103.16 An episode's estimate includes the simulated person when one serves the run
    Given a layers run with the simulated person on
    When a panel episode is admitted
    Then its estimate includes the simulated person's call
    And after the person answered, the run's spend holds the call under the episode's tag

  Scenario: B103.3 A budgeted run on fast needs the usage stream
    Given a layers spec with a budget of 8 euros on the "fast" profile
    And no usage stream
    When the run starts
    Then it is refused naming the usage stream it needs
    And no episode ran

  Scenario: B103.3 Elsewhere a run without the stream says its meter is partial
    Given a layers spec with a budget of 8 euros on the "stub" profile
    And no usage stream
    When the run finishes
    Then its report says the meter is partial: failed episodes and interrupted reflection are missing

  Scenario: B103.4 A panel episode the cap cannot pay for is not played
    Given a layers run whose meter reads within one episode's estimate of its cap
    When a candidate's panel is played
    Then the episode that does not fit is not played
    And the step records its spend without a decision
    And the run stops for its budget

  Scenario: B103.4 A round's episode the cap cannot pay for is refused with 409
    Given a layers run whose meter reads within one episode's estimate of its cap
    When the round's learner asks for an episode within its allowance
    Then the job API answers 409 with the cause "meter"
    And no session was opened

  Scenario: B103.4 A reflection call the cap cannot pay for is refused with 409
    Given a layers run whose meter reads within one reflection call's estimate of its cap
    When the round's learner asks to admit a reflection call
    Then the job API answers 409 with the cause "meter"

  Scenario: B103.4 Admission covers the stream's lag with the learner's own count
    Given a round whose learner reports $0.40 of reflection so far
    And the usage stream holds $0.25 of that round's reflection
    When the learner asks to admit a reflection call
    Then admission counts $0.40 for the round's reflection

  Scenario: B103.8 Failed episodes and their retries are on the meter
    Given a panel episode that failed transiently twice before it was graded
    And the usage stream holds the model calls of all three attempts
    When the step is recorded
    Then the step's spend holds the calls of all three attempts

  Scenario: B103.8 An episode that ended in a harness error is on the meter
    Given a round's episode that ended in a harness error after 4 model calls
    When the step is recorded
    Then the step's spend holds its 4 calls

  Scenario: B103.9 An interrupted learner's reflection is on the meter
    Given a round whose learner made 5 reflection calls and exited 75
    And whose resumed learner made 3 more and finished
    When the step is recorded
    Then the step's reflection spend holds 8 calls

  Scenario: B103.11 A step's spend and a run's total are the meter's
    Given a finished layers run with a baseline, 3 steps and a sealed measurement
    When its log is folded
    Then each step's spend is the meter's for its work units, by role family and by purpose
    And the run's total is the meter's for its account
    And the baseline, the steps and the measurement sum to it

  Scenario: B103.11 A run's meter counts no call an earlier run of the same name made
    Given a usage stream holding calls an archived run made under the account of the run
    When a new run of the same name opens its meter and makes its own calls
    Then the run's total counts only the new run's calls

  Scenario: B103.11 A resumed run's meter counts its calls from before the restart
    Given a run that made calls before its job stopped
    When its job is started again and its meter opens
    Then the run's total counts the calls made since the run started

  Scenario: B103.12 An experiment counts an unfinished run's metered spend
    Given an experiment whose first run was interrupted after spending €4.20 on the meter, measurement and failed episodes included
    When the experiment's spend is read
    Then it is €4.20

  Scenario: B103.12 Work that fits its run's cap but not its experiment's does not start
    Given an experiment capped at €20 that has spent €19.95 over its runs
    And its current run, capped at €10, has spent €2
    When a panel episode estimated at €0.08 would start
    Then it is not played
    And the run stops for its experiment's budget

  Scenario: B103.15 Measuring a baseline condition spends the baseline's budget only
    Given an experiment capped at €80 with no spend
    And a baseline condition for "retail" measured under its own cap of €32, spending €30.50
    When the experiment's spend and the baseline's are read
    Then the experiment's spend is €0
    And the baseline's spend is €30.50 on account "baseline-retail-v1"

  Scenario: B103.11 habitat spend prints one account's reading
    Given a usage stream with records of two accounts
    When "habitat spend --account run-a" runs
    Then it prints run-a's calls, tokens by class and dollars per work unit and role family
    And it prints nothing of the other account


  Scenario: B103.13 A measurement's aggregate short of its arms' archives is named
    Given a sealed measurement whose aggregate holds 30 answered agent calls while its arms archived 36 episodes
    When control's meter reads the measurement
    Then the measurement's spend is the arms' archived spend
    And the run names the gap

  # Design note 156 D3, found on 8 Dec 2026 (note 157): an episode ended by the context window
  # counts the call its model refused; the gateway records that call as refused.

  Scenario: D3 An episode ended by the context window is witnessed without the call its model refused
    Given an episode the rollout ended at the context window, its harness counting 24 agent calls and the customer 8
    When its archive's witness is read
    Then the witness counts 23 agent calls and 8 customer calls
    And records of 23 answered agent calls, one refused and 8 answered customer calls cover it
    Given an episode that ended otherwise, its harness counting 24 agent calls and the customer 8
    When its archive's witness is read
    Then the witness counts 24 agent calls and 8 customer calls
