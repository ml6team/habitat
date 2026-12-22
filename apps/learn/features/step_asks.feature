Feature: A step asks for its code and one line on what it does
  The lab runner's provider refused asks of the harness's agents as requests for the model's
  reasoning. Every step of an agent asked for a field named `reasoning` beside its code. The
  runner every agent shares now asks for the code and one short line on what the step does,
  and shows that line in the later asks of the run. The models are scripted: no model and no
  network is called. Design note 159, "A step asks for its code and one line on what it
  does".

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.122 No ask of a step asks the model for its reasoning
    Given a main model that looks, reads and then submits
    When the diagnosis is run
    Then the main model was asked 3 times
    And no ask of the main model holds "reasoning"
    And no ask of the main model holds "step-by-step"

  Scenario: B159.123 An earlier step's line is not shown as reasoning
    Given a main model that looks, reads and then submits
    When the diagnosis is run
    Then ask 2 of the main model holds "Note: Look first."
    And ask 2 of the main model does not hold "Reasoning:"

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B159.122 A step is asked for a line on what it does and for its code
    Given a main model that looks, reads and then submits
    When the diagnosis is run
    Then every ask of the main model names the output fields "note" and "code"
    And every ask of the main model holds "One short line on what this step's code does."
    And the result holds the diagnosis and no error

  Scenario: B159.124 A reply of prose and a fenced block is read as the step's line and code
    Given a model's reply that explains its next step and ends with one fenced block of Python
    When the agent's adapter reads it for a step's line and code
    Then the line is the prose and the code is the block's content

  Scenario: B159.124 A reply that invokes the interpreter is read as the step's line and code
    Given a model's reply that explains its next step and then invokes the interpreter with its code
    When the agent's adapter reads it for a step's line and code
    Then the line is the prose and the code is the invocation's

  Scenario: B159.125 The run still counts its steps and returns what was submitted
    Given a main model that looks, reads and then submits
    When the diagnosis is run
    Then the run counts 3 iterations
    And the result holds the diagnosis and no error
