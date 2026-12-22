Feature: Control admits an agent beside a metered run, tags its calls and records what it used
  An agent of the harness (the diagnostic agent, and the agents after it) is a recursive
  language model on the learn service. Beside a metered run, control admits the agent at its
  token cap's cost before it starts, gives both its models the run's meter tag for the work
  `<agent>-<loop>`, and records the tokens it used as the run's learner spend when it ends.
  From the command line, with no run beside it, an agent is capped and not admitted, and its
  calls are tagged to the account `harness`. The learn service is a fake and the meter reads no
  stream: no model is called. Design note 159, B159.42 and B159.45.

  Scenario: B159.42 An agent whose cap's cost the run's budget cannot hold is not started
    Given a metered run "exp-1-layers-s0" with a budget of 1.00
    And an agent "diagnose" for the loop "loop-2" capped at 2000000 tokens
    When control runs the agent beside the run
    Then the agent is not admitted, with the meter's reason "the run's budget of 1.00 cannot hold"
    And the learn service was asked nothing
    And the run's learner spend for the work "diagnose-loop-2" is 0.00

  Scenario: B159.45 Both of an admitted agent's models carry the run's meter tag for its work
    Given a metered run "exp-1-layers-s0" on a lab runner model, with no budget
    And an agent "diagnose" for the loop "loop-2" capped at 500000 tokens
    And a learn service that answers with two diagnoses and the usage of both models
    When control runs the agent beside the run
    Then the agent is admitted
    And the learn service was asked once at "/diagnose"
    And the request's model and second model each send the tag "exp-1-layers-s0/diagnose-loop-2/-"
    And the request's model is on the lab runner model and its second model on the profile's own route
    And the request's caps hold 500000 tokens
    And the request holds the body control was given

  Scenario: B159.45 The tokens an agent used are the run's learner spend when it answers
    Given a metered run "exp-1-layers-s0" with a budget of 100.00
    And an agent "diagnose" for the loop "loop-2" capped at 2000000 tokens
    And a learn service that answers with two diagnoses and the usage of both models
    When control runs the agent beside the run
    Then the agent is admitted
    And the agent's answer is the learn service's
    And the run's learner spend for the work "diagnose-loop-2" is the price of the usage it reported

  Scenario: B159.45 The tokens an agent used are the run's learner spend when it returns an error
    Given a metered run "exp-1-layers-s0" with a budget of 100.00
    And an agent "diagnose" for the loop "loop-2" capped at 2000000 tokens
    And a learn service that answers with the error "token cap of 2000000 reached after 7 iterations" and its usage
    When control runs the agent beside the run
    Then the agent is admitted
    And the agent's error is "token cap of 2000000 reached after 7 iterations"
    And the run's learner spend for the work "diagnose-loop-2" is the price of the usage it reported

  Scenario: B159.45 A learn service that does not answer is an error, and nothing is recorded as used
    Given a metered run "exp-1-layers-s0" with a budget of 100.00
    And an agent "diagnose" for the loop "loop-2" capped at 2000000 tokens
    And a learn service that does not answer
    When control runs the agent beside the run
    Then the agent is admitted
    And the agent's error names the learn service
    And the run's learner spend for the work "diagnose-loop-2" is 0.00

  Scenario: B159.42 An agent run from the command line is capped, not admitted, and tagged to the account "harness"
    Given no run beside the agent
    And an agent "diagnose" for the loop "an experiment" capped at 300000 tokens
    And a learn service that answers with two diagnoses and the usage of both models
    When control runs the agent beside the run
    Then the agent is admitted
    And the request's model and second model each send the tag "harness/diagnose-an-experiment/-"
    And the request's caps hold 300000 tokens

  Scenario: B159.42 The diagnose command takes a token cap
    When the diagnose command's options are listed
    Then they include "--tokens"
