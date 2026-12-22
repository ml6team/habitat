Feature: The collector's delivery of open spans to control's ingest
  The collector's record pipeline drops sealed and outbound spans and sends the rest to
  control as OTLP over HTTP in JSON; control writes them to the trace record. Four walls keep
  sealed spans out: the collector's filter, the ingest, the table, the database. Design note
  150 §4 and §7.

  Scenario: B150.4 A request without the collector's token is refused, and nothing is read
    Given control's ingest with the token "hab-ingest-secret" on a trace record
    When a batch is posted with no token, with another token and with the token as a basic credential
    Then each is answered 401 and the trace record was asked for nothing
    And the body of none was read

  Scenario: B150.4 Without a token configured the route does not exist
    Given control's app with no ingest token configured
    When a batch is posted to the ingest's address
    Then it is answered 404 and nothing was mounted

  Scenario: B150.3 A sealed span is refused by the ingest, counted and named
    Given control's ingest with the token "hab-ingest-secret" on a trace record
    When a batch of 2 open spans and 1 sealed span is posted with the token
    Then it is answered 200 with a partial success that rejects 1 span and names the sealed one
    And the trace record holds the 2 open spans and nothing of the sealed one
    And the ingest's counts say 2 written and 1 sealed span refused

  Scenario: B159.23 A span that names another environment is refused by the ingest, counted and named
    Given control's ingest for the environment "commerce-demo", with the token "hab-ingest-secret", on a trace record
    When a batch of 1 span of "commerce-demo", 1 span of "support-desk" and 1 span that names no environment is posted with the token
    Then it is answered 200 with a partial success that rejects 1 span and names the one of another environment
    And the trace record holds the other 2 spans and nothing of the refused one
    And the ingest's counts say 2 written and 1 span of another environment refused

  Scenario: B159.23 An ingest that serves no named environment refuses no span for its environment
    Given control's ingest with the token "hab-ingest-secret" on a trace record
    When a batch of 1 span of "commerce-demo", 1 span of "support-desk" and 1 span that names no environment is posted with the token
    Then it is answered 200 with an empty body
    And the ingest's counts say 3 written and 0 spans of another environment refused

  Scenario: Note 150 §7 A body the ingest cannot parse is answered 400
    Given control's ingest with the token "hab-ingest-secret" on a trace record
    When a body that is not JSON, a JSON body that is no trace export and a protobuf body are posted with the token
    Then each is answered 400 and the trace record was asked for nothing

  Scenario: B150.25 While the record cannot be reached the ingest answers 503
    Given control's ingest with the token "hab-ingest-secret" on a trace record that cannot be reached
    When a batch of 2 open spans and 1 sealed span is posted with the token
    Then it is answered 503 with a retry-after header

  Scenario: B150.22 A batch is answered once its rows are written, compressed or not
    Given control's ingest with the token "hab-ingest-secret" on a trace record
    When the recorded spans of one episode are posted with the token, once plain and once gzipped
    Then both are answered 200 with an empty body
    And the trace record holds each span once
