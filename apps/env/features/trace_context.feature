Feature: The customer's model endpoint keeps the episode's headers through the env runtime
  Control puts an open episode's run, case, episode and trace context on the customer's model
  endpoint, where the meter's tag and a sealed run's mark already ride. The runtime changes
  the endpoint's seed and retries before it hands it to the pack's customer; the headers pass
  through unchanged, and a sealed endpoint gains none. Design note 150 §4.

  Scenario: B150.12 A sealed customer endpoint leaves the runtime with its mark and no trace header
    Given a customer endpoint that carries the sealed mark and a meter tag
    When the runtime prepares it for a session with seed 7
    Then it sends the sealed mark and the meter tag, and no run, case, episode or trace context
    And it samples with seed 7

  Scenario: B150.20 An open customer endpoint leaves the runtime with its four headers
    Given a customer endpoint that carries the trace headers of run "run-a", case "j1#4" and episode "ep-7" and a meter tag
    When the runtime prepares it for a session with seed 7
    Then it sends the run, the case, the episode and the episode's trace context, beside the meter tag
    And it samples with seed 7
