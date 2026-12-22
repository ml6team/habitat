Feature: Sealed traces never reach an advisory platform
  The collector writes every span to the trace store, which the grader reads, and sends to
  the optional platforms, Langfuse among them since design note 150, only spans that are
  neither marked sealed nor the gateway's outbound calls. A sealed run marks its model calls
  (note 067) and its tool calls (note 095), so an open episode's tool spans reach a platform
  that is switched on and a sealed one's never do. Design notes 067, 095 and 150 §10; note
  059, B059.13.

  Scenario: B095.1 Every advisory pipeline drops spans marked sealed, of every kind
    When the collector's configuration is read with every optional pipeline
    Then every pipeline that exports to an advisory platform runs the sealed filter first
    And every condition of the sealed filter is one this check can evaluate
    And the sealed filter drops a sealed model span, a sealed tool span and an outbound span

  Scenario: B067.2 The trace store keeps every span
    When the collector's configuration is read with every optional pipeline
    Then the pipeline that writes the trace store runs no filter
    And no advisory exporter shares a pipeline with the trace store

  Scenario: B095.6 Unmarked tool spans and model spans reach the advisory platforms
    When the collector's configuration is read with every optional pipeline
    Then every condition of the sealed filter is one this check can evaluate
    And the sealed filter keeps an unmarked tool span and an unmarked model span

  @docker
  Scenario: B150.44 The collector starts on its default configuration, with no Langfuse pipeline
    Given the collector running its default configuration alone
    When a sealed model span, a sealed tool span, an unmarked model span, an unmarked tool span and an outbound span arrive at it
    Then its trace store holds all five spans and it names no Langfuse exporter

  @docker
  Scenario: B150.45 With the Langfuse pipeline switched on, an open episode arrives as one trace with the episode as its session
    Given the collector running its configuration with a stand-in for Langfuse
    When the spans of an open episode, with control's root span, and a sealed span of another trace arrive
    Then the stand-in for Langfuse received the episode's spans in one trace, each with the episode as its session
    And it received nothing of the sealed span

  @docker
  Scenario: B095.7 The collector keeps sealed spans out of the advisory exporter
    Given the collector running its configuration with a stand-in for Langfuse
    When a sealed model span, a sealed tool span, an unmarked model span, an unmarked tool span and an outbound span arrive
    Then the trace store holds all five spans
    And the stand-in for Langfuse received only the unmarked model span and the unmarked tool span
