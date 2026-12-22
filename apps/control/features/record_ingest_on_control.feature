Feature: The collector's delivery reaches the ingest on control's own app
  Control's API is read-only but for its named write paths. The ingest of open spans is one
  of them where it is mounted, and only there. Design note 150 §7; found by the join's run
  on a throwaway stack, where the read-only guard answered the collector 405.

  Scenario: B150.4 Without the ingest mounted, a delivery is refused as any other write is
    Given control's app with no ingest mounted
    When the collector posts a batch of spans to the ingest's address
    Then the answer is 405 and nothing is written

  Scenario: B150.4 With the ingest mounted, a delivery without the token is 401
    Given control's app with the ingest mounted on a trace record
    When the collector posts a batch of spans to the ingest's address without its token
    Then the answer is 401 and nothing is written

  Scenario: B150.22 With the ingest mounted, a delivery with the token is written
    Given control's app with the ingest mounted on a trace record
    And the built pages are served at the root
    When the collector posts a batch of spans to the ingest's address with its token
    Then the answer is 200 and the spans are in the trace record
