Feature: One decision asked again on a recorded prefix
  The replay screen asks a seated role for its next action on the recorded conversation up to a
  decision. `/step` runs the candidate's decision path (the episode's delivery for its triage
  label, resolve, argument repair, the loop's holds, the plugins' hooks and the verifier) and
  answers the next outward action: calls, a reply, a refusal or none, with the usage. It runs
  no tool, opens no session and plays no episode. Offline: a scripted model and a fake sandbox.
  Design note 141 §2.

  Scenario: B141.6 A step whose profile names plugins is refused on a rollout without a sandbox
    Given a prefix that looked up order "#W1"
    And the guard plugin "lookup_before_write"
    When a step is asked on a rollout without a sandbox
    Then the step is refused with 422

  Scenario: B141.6 A model that cannot be reached answers 503, which may be asked again
    Given a prefix that looked up order "#W1"
    And a model that cannot be reached
    When a step is asked
    Then the step is refused with 503, naming "ModelConnectionError"

  Scenario: B141.6 A spent gateway budget answers 409, naming it
    Given a prefix that looked up order "#W1"
    And a model whose key is past its gateway budget
    When a step is asked
    Then the step is refused with 409, naming "GatewayBudgetError"

  Scenario: B141.6 A proposed call is answered, not run, and no session opens
    Given a prefix that looked up order "#W1"
    And the model proposes cancel_pending_order on "#W1"
    When a step is asked through the API
    Then the answer is the call cancel_pending_order on "#W1"
    And no tool ran and no session opened
    And the answer reports the model's usage

  Scenario: B141.6 A middleware's hold is decided again, and the answer is the next outward action
    Given a prefix whose last lookup failed
    And the profile turns on "retry_before_reply"
    And the model replies "Sorry, I could not find it.", then proposes get_order_details on "#W2"
    When a step is asked
    Then the answer is the call get_order_details on "#W2"
    And the model was asked twice, the second time with the reminder

  Scenario: B141.6 The loop's state comes from the prefix: a lookup made there is not asked for again
    Given a prefix that looked up order "#W1"
    And the profile turns on "lookup_first"
    And the model replies "Your order is pending."
    When a step is asked
    Then the answer is the reply "Your order is pending."

  Scenario: B141.6 Argument repair shapes the proposed call
    Given a prefix that names order "#W1" but never looked it up
    And the profile turns on "argument_repair"
    And the model proposes get_order_details with the order id wrapped in a schema
    When a step is asked
    Then the answer is the call get_order_details on "#W1"

  Scenario: B141.6 A call every plugin refuses is answered as refused
    Given a prefix that names order "#W1" but never looked it up
    And the guard plugin "lookup_before_write"
    And the model proposes cancel_pending_order on "#W1"
    When a step is asked
    Then the answer is refused, naming "lookup_before_write"
    And the sandbox session was opened and closed

  Scenario: B141.6 A guard's state is rebuilt from the prefix's calls
    Given a prefix that looked up order "#W1"
    And the guard plugin "lookup_before_write"
    And the model proposes cancel_pending_order on "#W1"
    When a step is asked
    Then the answer is the call cancel_pending_order on "#W1"
    And no tool ran and no session opened

  Scenario: B141.6 A write the verifier vetoes is answered as refused
    Given a prefix that looked up order "#W1"
    And the profile turns on the verifier, which vetoes every write
    And the model proposes cancel_pending_order on "#W1"
    When the step is decided
    Then the answer is refused, naming "the verifier"

  Scenario: B141.6 A reply a reply check holds twice is answered as refused
    Given a prefix that looked up order "#W1"
    And a reply check that holds every promise of a refund
    And the model replies "Your refund is on its way.", then "A refund will follow."
    When a step is asked
    Then the answer is refused, naming "refund_check"

  Scenario: B141.6 A composite tool a plugin provides counts as a call and does not run
    Given a prefix that names order "#W1" but never looked it up
    And the composite tool plugin "find_order"
    And the model proposes find_order on "#W1"
    When a step is asked
    Then the answer is the call find_order on "#W1"
    And the plugin's run hook was never called

  Scenario: B141.6 The delivered playbook items follow the episode's triage label
    Given a prefix that looked up order "#W1"
    And a context with a playbook item for returns and one for cancellations
    And the model replies "Which items would you like to return?"
    When a step is asked with the triage label "return"
    Then resolve was delivered the returns item only
