Feature: The usage stream holds every model call's usage and nothing else
  The collector writes a usage stream for control beside the trace store: the gateway's
  model-call spans only, sealed spans dropped, attributes cut to an allow-list so no prompt,
  completion, tool argument or tool result ever reaches it. The configuration is parsed and
  its conditions evaluated here; the Docker scenario runs the pinned gateway and collector
  with the scripted model, at no model spend. Design note 103.

  Scenario: B103.2 The usage pipeline drops sealed, outbound, tool and non-model spans
    When the collector's configuration is read
    Then the usage pipeline runs its filter before any export
    And every condition of its filter is one this check can evaluate
    And the filter drops a sealed model span, an outbound span, a tool span and a span that is not a model call
    And the filter keeps an unmarked model span

  Scenario: B103.2 The usage pipeline keeps only allow-listed attributes
    When the collector's configuration is read
    Then the usage pipeline keeps only the meter tag, the role, the request and response models, the four usage counts and the HTTP status
    And no attribute the gateway's tracing policy records as a payload is among them

  Scenario: B103.2 The usage stream is control's, the trace store the grader's
    When the compose file is read
    Then control mounts the usage store read-only and does not mount the trace store
    And the grader does not mount the usage store

  @docker
  Scenario: B103.14 The pinned gateway records each model call's tag and usage
    Given the pinned agentgateway and collector, and the scripted model behind a route
    When a governed episode and a reflection call run with meter tags
    Then the usage stream holds one record per model call with its tag, its role and its usage
    And it holds no prompt, completion, tool argument or tool result
    And the lag from a call's end to its record is reported

  @docker
  Scenario: B103.14 A key past its token budget answers 429 with the budget marker
    Given the pinned agentgateway with a key whose token budget is 100 tokens
    When the key makes calls until the gateway refuses one
    Then the refusal is 429 and its body holds the budget marker
