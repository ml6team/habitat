Feature: Every reader of a log in control reads its complete lines
  Writers append whole lines under the file's lock and readers take no lock, so a read can
  meet a line still being appended. Every reader of a run's log in control, and the
  scheduler's own log, keeps the text up to the last newline, as the run's store does since
  B069.16; a complete line that does not parse is still refused. The logs here are the
  sample run's, with half of one more envelope appended, as a writer leaves it mid-append.
  Design note 094.

  Scenario: B094.1 A complete line that is not an event is refused
    Given the sample run's log whose last line is complete but not an event
    When the shared reader reads it
    Then it is refused naming line 2754
    When "habitat replay --check-only" checks it
    Then the command fails naming line 2754

  Scenario: B094.2 No module in control parses a log but the store
    When control's source is walked
    Then only shell/store.py imports load or parse_jsonl from habitat_core.jsonl

  Scenario Outline: B094.3 A one-shot command reads a log whose last line is half written
    Given the sample run's log whose last line is half written
    When <command> runs on it
    Then it succeeds and prints "<printed>"

    Examples:
      | command                         | printed                                 |
      | "habitat replay --check-only"   | 2753 events                             |
      | "habitat town replay-check"     | every day's replay matches the log      |
      | "habitat rescore"               | recorded:                               |
      | "habitat scorecard"             | environment environment:                |
      | "habitat requests list"         | no request is open                      |

  Scenario: B094.4 The orchestrator's page serves a run whose last line is half written
    Given the sample run's log whose last line is half written
    When the orchestrator's page asks for the latest run
    Then it holds the sample run's 2753 events

  Scenario: B094.5 The orchestrator's checkpoint is the last complete line
    Given the sample run's log whose last line is half written
    When the orchestrator reads the run's tail
    Then it names seq 2752 and that envelope's hash

  Scenario: B094.6 The scheduler's log is read up to its last complete line
    Given a scheduler's log of two jobs whose last line is half written
    When the scheduler's log is read
    Then it holds the job events before that line
    When the rest of that line is written
    And the scheduler's log is read
    Then it holds every job event

  Scenario: B094.6 A scheduler's log with a complete line that is not a job event is refused
    Given a scheduler's log of two jobs whose last line is complete but not a job event
    When the scheduler's log is read
    Then the read is refused as not a scheduler log
