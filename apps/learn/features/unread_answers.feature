Feature: An answer of the lab runner that cannot be read as a step
  A model served through an agent harness sometimes writes a step's code as an invocation of
  the interpreter, the way it writes a tool call, and an ask of 20 steps was lost to one such
  answer. The runner every agent shares reads that form, and asks once more for an answer it
  still cannot read. It asks again for nothing else. The models are scripted: no model and no
  network is called. Design note 159, "An answer of the lab runner that cannot be read as a
  step".

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.118 An ask the model's server failed is not asked again
    Given a main model whose second call fails at its server
    When the diagnosis is run
    Then the main model was called 2 times
    And the result holds no diagnosis and an error that names the server's failure

  Scenario: B159.119 A step that cannot be read twice in a row ends the run as before
    Given a main model that answers its second step in prose alone, 2 times in a row
    When the diagnosis is run
    Then the main model was called 3 times
    And the result holds no diagnosis and an error that says "AdapterParseError"

  Scenario: B159.120 An invocation with no code and no fenced block cannot be read
    Given a model's reply that explains its next step and then invokes a tool with no code parameter
    When the agent's adapter reads it for a step's reasoning and code
    Then the adapter refuses it

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B159.120 A step written as an invocation of the interpreter is read
    Given a model's reply that explains its next step and then invokes the interpreter with its code
    When the agent's adapter reads it for a step's reasoning and code
    Then the reasoning is the prose and the code is the invocation's

  Scenario: B159.120 Of several invocations in one reply only the first is the step
    Given a model's reply that explains its next step and then invokes the interpreter twice
    When the agent's adapter reads it for a step's reasoning and code
    Then the reasoning is the prose and the code is the first invocation's alone

  Scenario: B159.120 A reply of prose and a fenced block is read as before
    Given a model's reply that explains its next step and ends with one fenced block of Python
    When the agent's adapter reads it for a step's reasoning and code
    Then the reasoning is the prose and the code is the block's content

  Scenario: B159.120 A diagnosis whose step is written as an invocation is returned
    Given a main model that writes its second step as an invocation of the interpreter
    When the diagnosis is run
    Then the main model was called 3 times
    And the result holds the diagnosis and no error

  Scenario: B159.121 An answer that cannot be read is asked for once more inside the run
    Given a main model that answers its second step in prose alone, 1 time in a row
    When the diagnosis is run
    Then the main model was called 4 times
    And the result holds the diagnosis and no error
    And the run counts 3 iterations and the tokens of all 4 calls
