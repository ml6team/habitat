Feature: The tool lock is written from the packs
  The grader loads the workspace's packs and writes, per department, the agent-side tools
  a badge may grant. A person reviews the diff and commits it. Design note 076.

  Scenario: B076.13 The lock lists a department's agent-side tools across its retrieval variants
    Given the in-memory workspace, whose shop offers a search variant with one more tool
    When the tool lock is written
    Then "shop" grants "cancel", "count", "look" and "search", in that order

  Scenario: B076.13 A customer-side tool is never granted
    Given a department whose pack offers a customer-side tool
    When its tools are locked
    Then only its agent-side tools are granted

  Scenario: B076.13 The lock file is what the gateway renderer reads
    Given the in-memory workspace, whose shop offers a search variant with one more tool
    When the tool lock is written with the command line
    Then the constitution holds tools.lock.json, which loads as a tool lock naming "shop"
