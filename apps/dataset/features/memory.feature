Feature: The memory server
  The memory banks of one environment, read at one address and written at another, as the
  environment's tracker role. The lab agent's own bank is read at a third address, which only
  the lab agent is given. Design note 159 §3, §4, "How step 3 is built" and "How steps 4 and 5
  are built".

  Scenario: B159.86 The reading address does not serve the lab agent's bank
    Given a memory server
    When the bank "lab_agent" is read at the reading address
    Then the answer is a refusal saying the reading address of memory does not serve the bank lab_agent
    And the reading address's read names the banks "agent, precedents"

  Scenario: B159.86 The lab agent's address offers read alone, for every bank
    Given a memory server
    When the tools of the lab address are listed
    Then they are "read"
    And the lab address's read names the banks "agent, precedents, lab_agent"

  Scenario Outline: B159.86 A writing tool is not callable at the lab agent's address
    Given a memory server
    When "<tool>" is called at the lab address
    Then the answer is a refusal saying the lab address of memory has no tool "<tool>"

    Examples:
      | tool     |
      | remember |
      | edit     |
      | index    |
      | report   |

  Scenario: B159.57 The reading address offers read alone
    Given a memory server
    When the tools of the reading address are listed
    Then they are "read"
    When the tools of the writing address are listed
    Then they are "read, remember, edit, index, report"

  Scenario Outline: B159.57 A writing tool is not callable at the reading address
    Given a memory server
    When "<tool>" is called at the reading address
    Then the answer is a refusal saying the reading address of memory has no tool "<tool>"

    Examples:
      | tool     |
      | remember |
      | edit     |
      | index    |
      | report   |

  Scenario: B159.57 An entry whose bank is no bank is refused
    Given a memory server
    When an entry is remembered in the bank "customers" at the writing address
    Then the answer is a refusal saying the bank is one of agent, precedents, lab_agent

  Scenario Outline: B159.71 No tool takes a workspace or an environment, and none runs a query
    Given a memory server
    Then no tool of either address has an argument "workspace", "environment", "sql" or "query"
    When "<tool>" is called at the writing address with the argument "<argument>"
    Then the answer is a refusal saying it takes no argument "<argument>"

    Examples:
      | tool     | argument    |
      | read     | workspace   |
      | read     | sql         |
      | remember | environment |
      | edit     | workspace   |
      | index    | environment |
      | report   | query       |

  Scenario: B159.71 A scope names a place and never a case, a run or an environment
    Given a memory server
    When a report is asked for a scope naming "environment"
    Then the answer is a refusal saying a scope holds experiment, experiment_run, loop, department, agent
    When a report is asked for a scope naming "case"
    Then the answer is a refusal saying a scope holds experiment, experiment_run, loop, department, agent

  Scenario: B159.71 An entry past its size is refused with the reason
    Given a memory server
    When an entry with a name of 121 characters is remembered at the writing address
    Then the answer is a refusal saying at most 120 characters
    When an entry with a content of 4001 characters is remembered at the writing address
    Then the answer is a refusal saying at most 4000 characters
    When an entry with no content is remembered at the writing address
    Then the answer is a refusal saying needs 'content'

  @docker
  Scenario: B159.71 An entry that exists is not remembered again, and one that does not is not edited
    Given a memory server on an environment's database
    And the entry "telco-checklist" remembered in the bank "agent"
    When the entry "telco-checklist" is remembered in the bank "agent" again
    Then the answer is a refusal saying use edit
    When the entry "never-written" is edited in the bank "agent"
    Then the answer is a refusal saying use remember
    When an entry is remembered from a record the environment does not hold
    Then the answer is a refusal saying holds no record
    And the bank "agent" holds one version of "telco-checklist" and nothing else

  @docker
  Scenario: B159.57 Nothing is written at the reading address
    Given a memory server on an environment's database
    When "remember" is called at the reading address with an entry for the bank "lab_agent"
    Then the answer is a refusal saying the reading address of memory has no tool "remember"
    And the memory banks are empty
    When the same entry is remembered at the writing address
    Then it is written at version 1 by the tracker at the server's clock

  @docker
  Scenario: B159.86 The lab agent's bank is read at the lab agent's address and nowhere else
    Given a memory server on an environment's database
    And the entry "strategy" remembered in the bank "lab_agent"
    And the entry "telco-checklist" remembered in the bank "agent"
    When the bank "lab_agent" is read at the reading address
    Then the answer is a refusal saying the reading address of memory does not serve the bank lab_agent
    When the bank "lab_agent" is read at the lab address
    Then the entries that come are "strategy"
    When the bank "agent" is read at the lab address
    Then the entries that come are "telco-checklist"
    When the bank "agent" is read at the reading address
    Then the entries that come are "telco-checklist"

  @docker
  Scenario: B159.71 An entry is remembered at version 1 and an edit is a new version
    Given a memory server on an environment's database
    And the entry "telco-checklist" remembered in the bank "agent"
    When the entry "telco-checklist" is edited in the bank "agent"
    Then the answer says version 2
    And the record keeps both versions, the earlier text unchanged
    And reading the bank "agent" returns the entry once, at version 2 with the new text
    And a search for a word of the earlier text alone finds nothing

  @docker
  Scenario: B159.71 Read returns the current entries that match, newest first
    Given a memory server on an environment's database
    And three entries remembered in the bank "precedents" at three times
    When the bank "precedents" is read
    Then the three entries come newest first, each with its bank, entry, version, about, content, writer, time and record
    When the bank "precedents" is read for the words "refund window"
    Then only the entries holding both words come
    When the bank "precedents" is read about the agent "ava"
    Then only the entries about that agent come
    When the bank "precedents" is read with a limit of 1
    Then one entry comes and the answer says it was cut
    When the bank "agent" is read
    Then no entry comes

  @docker
  Scenario: B159.71 Index adds the episodes not indexed yet with their experiment run and loop
    Given a memory server on an environment's database
    And a record with an archived episode of loop 2 of an experiment
    When "index" is called at the writing address for experiment run 1 and loop 2
    Then the answer says 1 episode and 3 rows were added, all of loop 2
    And the index's rows carry the experiment, experiment run 1 and loop 2
    When "index" is called at the writing address for experiment run 1 and loop 2
    Then the answer says 0 episodes and 0 rows were added

  @docker
  Scenario: B159.71 Report returns the scope's figures from the measures
    Given a memory server on the loaded export's database
    When a report is asked for the agent "billing-agent"
    Then each partition has its completion rate, wall time, tokens and hand-overs, each with its count
    And the figures are the metrics server's for the same agent
    When a report is asked for an agent the record does not hold
    Then every figure is left out and the answer says why
