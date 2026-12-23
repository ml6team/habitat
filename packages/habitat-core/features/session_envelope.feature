Feature: A harness profile names only tools the agent's sessions offer, and its retrieval fits the context window
  The envelope reads what the agent's sessions offer per department and retrieval choice:
  the tools, the length of the policy each puts in the prompt, and the agent's context
  window. Unknown tool names and a retrieval the window cannot hold are outside it, before
  any episode runs. Design note 065.

  Background:
    Given an agent "kai" with sessions in "retail" and "banking"
    And retail offers "find_user", "get_order" and "cancel_order" with a policy of 6699 characters
    And banking offers "get_user" and "grep" with a policy of 5746 characters
    And banking on "bm25" offers "get_user" and "KB_search" with a policy of 5734 characters
    And banking on "full_kb" offers "get_user" with a policy of 866655 characters

  Scenario: B065.1 A hidden tool no session offers is outside the envelope
    Given a context window of 16384 tokens
    When a candidate of "kai" hides "lookup_first"
    Then the envelope names "lookup_first"
    And the envelope names "find_user"

  Scenario: B065.1 A tool note for a tool no session offers is outside the envelope
    Given a context window of 16384 tokens
    When a candidate of "kai" notes the tool "renew_loan"
    Then the envelope names "renew_loan"

  Scenario: B065.1 A variant's tool is unknown without the variant
    Given a context window of 16384 tokens
    When a candidate of "kai" notes the tool "KB_search"
    Then the envelope names "KB_search"

  Scenario: B065.2 The whole knowledge base does not fit a 16k local context
    Given a context window of 16384 tokens
    When a candidate of "kai" chooses the retrieval "full_kb"
    Then the envelope names "full_kb"
    And the envelope names "866,655 characters"
    And the envelope names "32,768"

  Scenario: B065.3 A retrieval without a declared context window is outside the envelope
    Given no declared context window
    When a candidate of "kai" chooses the retrieval "bm25"
    Then the envelope names "context_window"

  # ADR information-rule (note 107): tool notes are context, so these two scenarios name their tool through
  # hidden tools, the field the check still reads from a harness candidate.
  Scenario: B065.7 A variant's own tool is known with the variant
    Given a context window of 16384 tokens
    When a candidate of "kai" chooses the retrieval "bm25" and hides the tool "KB_search"
    Then the envelope names nothing

  Scenario: B065.7 A tool of one of the agent's departments is known
    Given a context window of 16384 tokens
    When a candidate of "kai" hides "cancel_order" and "grep"
    Then the envelope names nothing

  Scenario: B065.7 The whole knowledge base fits a million-token window
    Given a context window of 1048576 tokens
    When a candidate of "kai" chooses the retrieval "full_kb"
    Then the envelope names nothing

  Scenario: B065.7 A person may give the policy a smaller share of the window
    Given a context window of 16384 tokens
    And an envelope whose policy share is 0.05
    When a candidate of "kai" chooses the retrieval "bm25"
    Then the envelope names "3,276"

  Scenario: B065.7 Without the sessions' offers the envelope checks what it checked before
    When a candidate of "kai" hides "lookup_first" and the offers are not given
    Then the envelope names nothing

  Scenario: B065.9 The local routes declare their model's Modelfile context window
    When the reference workspaces' models are read
    Then every Ollama agent route and option declares its Modelfile's num_ctx as its window
    And every local profile routes to at most two distinct models

  Scenario: B065.10 Summaries and logs recorded before note 065 keep their digests
    Given a summary recorded before note 065
    When it is loaded and dumped again
    Then its digest is unchanged
