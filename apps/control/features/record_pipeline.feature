@docker
Feature: The pinned collector's record pipeline, control's ingest and the spans table, live
  The pinned collector runs the repository's configuration in a throwaway container; control's
  ingest runs in this process on the throwaway Postgres. Every span sent names its environment,
  as the gateway's spans do, unless a scenario says otherwise. Design note 150 §4 and §7, and
  design note 159 §2a.

  Background:
    Given the pinned collector on the repository's configuration, delivering to control's ingest on the throwaway record

  Scenario: B150.1 Nothing of a sealed span or of the gateway's outbound span is sent to control
    When a batch of an open model span, an open tool span, a sealed model span, a sealed tool span whose mark is not "true" and an outbound span is sent to the collector
    Then control's ingest receives the two open spans and nothing of the other three
    And the trace store's file holds all five
    And the spans table holds the two open spans

  Scenario: B159.23 A span that names no environment is dropped from the record alone
    When a batch of a span that names its environment and a span that names none is sent to the collector
    Then control's ingest receives the span that names its environment and nothing of the other
    And the trace store's file holds all two

  Scenario: B150.2 A batch the record's filter cannot evaluate is dropped whole from the record
    Given the record's filter has one more condition, which fails on a span marked "probe"
    When a batch of an open span and a span marked "probe" is sent to the collector, and then a batch of one open span
    Then control's ingest receives the later batch's span and nothing of the first batch
    And the trace store's file holds all three

  Scenario: B150.22 Each span delivered is one row with its derived columns, and reads back as received
    Given an episode's start in the record's log, with its env session
    When the recorded spans of that episode are sent to the collector twice
    Then each span is one row, with its call, run, work, episode, case, role, model, tool, status and token columns by the rule
    And the rows turned back into OTLP equal the spans the collector delivered, attribute for attribute
    And the ingest answered every batch with success

  Scenario: B150.25 While the record cannot be reached the collector retries, and the spans arrive after
    Given the record cannot be reached by control
    When a batch of two open spans is sent to the collector
    Then control's ingest answers 503 and the spans table holds nothing
    When the record can be reached again
    Then the collector delivers the batch again and the spans table holds the two spans

  Scenario: B150.4 The collector's delivery carries the token of its secret file
    When a batch of two open spans is sent to the collector
    Then every request control's ingest received carried the bearer token of the collector's secret file
    And was OTLP over HTTP as JSON, not compressed

  Scenario: B150.23 Recorded spans replayed into the record are joined by the meter's tag and the env session
    Given an episode's start in the record's log, with its env session
    And a collector for replays on the repository's replay configuration, delivering to control's ingest
    And a span file as the trace store keeps it: the recorded spans of that episode, which carry no run, case or episode attribute, and a sealed span among them
    When "habitat spans replay" sends the span file to that collector
    Then the spans table holds every open span of the file and nothing of the sealed one
    And each model call's run and episode are those of its meter's tag, and the tool call's those of its env session
    And the episode's calls read in order of start through the trace record

  Scenario: Note 150 §10 A run's spans are replayed from the record to another pipeline
    Given an episode's start in the record's log, with its env session
    And a collector for replays on the repository's replay configuration, delivering to control's ingest
    And that episode's spans in the trace record
    When "habitat spans replay" sends the run's spans from the record to that collector
    Then that collector delivered each of the run's spans once more, and none is sealed

  Scenario: Note 150 §8 A replay is never sent to the ingest directly
    When "habitat spans replay" is pointed at control's ingest
    Then it refuses, saying a replay goes through a collector
