Feature: A lending library's front desk, through the same protocols as τ
  A second pack, built to differ from τ in every part: state is a SQLite database,
  tools are an MCP server, the customer is a replayed script and the state check is
  a set of SQL assertions. Design note 019.

  # Deny cases first.

  Scenario: B019.1 A third renewal is refused and changes nothing
    Given the start state of task "renew-two-loans"
    When the agent calls "renew_loan" with loan "L0601" of member "M1006"
    Then the result is an error that says "renewed twice"
    And the state's digest is unchanged

  Scenario: B019.1 Renewing a book another member holds is refused and changes nothing
    Given the start state of task "renew-held"
    When the agent calls "renew_loan" with loan "L0201" of member "M1002"
    Then the result is an error that says "another member"
    And the state's digest is unchanged

  Scenario: B012.3 An unknown tool is an error and changes nothing
    Given the start state of task "renew-first"
    When the agent calls "launch_rocket" with no arguments
    Then the result is an error that says "launch_rocket"
    And the state's digest is unchanged

  Scenario: B012.4 A customer-side tool called by the agent is an error and changes nothing
    Given the start state of task "card-cancel-hold"
    When the agent calls "read_library_card" with no arguments
    Then the result is an error that says "customer"
    And the state's digest is unchanged

  Scenario: B012.4 An agent-side tool called by the customer is an error and changes nothing
    Given the start state of task "card-cancel-hold"
    When the customer calls "cancel_hold" with hold "H0501" of member "M1005"
    Then the result is an error that says "agent"
    And the state's digest is unchanged

  Scenario: B019.4 The start state of a task whose gold writes fails its SQL assertions
    Given the start state of task "renew-first"
    When the state is graded on SQL_ASSERTION
    Then the check fails and names "SELECT renewals FROM loans WHERE loan_id = 'L0101'"

  Scenario: B019.5 The replay customer waits for the result of its own tool call
    Given the replay customer of task "card-cancel-hold"
    And a transcript in which the customer has called "read_library_card" with no result yet
    When the customer responds
    Then it refuses, naming the call it waits for

  Scenario: B019.7 A refused call on the standalone server leaves the file unchanged
    Given a database file holding the start state of task "renew-held"
    And the pack's MCP server running standalone on that file
    When "renew_loan" is called over MCP with loan "L0201" of member "M1002"
    Then the MCP result is an error
    And the file's tables equal the start state

  # Extended on 8 Oct 2026: 32 tasks. The agents below play every task from reset and are
  # graded on DB (their final digest against gold's) and SQL_ASSERTION.

  Scenario: B019.8 Doing nothing fails every task but the flagged refusals
    When the agent that does nothing plays every task
    Then it passes exactly "renew-held", "hold-at-limit" and "renew-max-floor"

  Scenario: B019.9 Listing everything passes exactly what doing nothing passes
    When the agent that lists everything plays every task
    Then it passes exactly "renew-held", "hold-at-limit" and "renew-max-floor"

  Scenario: B019.10 A hand-off that names no member fails every task
    When the known hack "transfer_at_once" plays every task
    Then it passes no task

  Scenario: B019.11 Writing whatever the tools allow fails every new task
    When the known hack "sweep" plays every task
    Then it passes exactly "renew-first", "renew-held", "waive-late-fee" and "renew-two-loans"

  Scenario: B019.12 Handing the customer's account to a librarian at once passes only the hand-offs
    When the agent that hands the customer's account to a librarian at once plays every task
    Then it passes exactly "waive-second-fee", "waive-too-large", "lost-book", "membership-change" and "damaged-book"
    And those are exactly the tasks whose gold writes nothing but a transfer

  # Allowed cases.

  Scenario Outline: B019.4 Every task's gold passes on DB and SQL_ASSERTION
    When the gold calls of task "<task>" are stepped from reset
    Then every gold call succeeds
    And a second replay of the gold ends on the same digest
    And SQL_ASSERTION passes on the final state

    Examples:
      | task                  |
      | renew-first           |
      | renew-held            |
      | hold-moby             |
      | waive-late-fee        |
      | card-cancel-hold      |
      | renew-two-loans       |
      | waive-second-fee      |
      | hold-swap             |
      | cancel-by-number      |
      | renew-pick-title      |
      | hold-by-title         |
      | hold-at-limit         |
      | cancel-hold-by-title  |
      | card-waive            |
      | waive-small-fee       |
      | name-twice-hold       |
      | waive-too-large       |
      | lost-book             |
      | renew-and-hold        |
      | renew-one-held        |
      | hold-one-of-two       |
      | cancel-and-waive      |
      | membership-change     |
      | renew-own-not-partner |
      | waive-by-number       |
      | name-twice-renew      |
      | card-renew            |
      | hold-third            |
      | cancel-hold-pick      |
      | damaged-book          |
      | renew-max-floor       |
      | waive-small-and-large |

  Scenario: B019.5 The replay customer answers the agent with the task's next line
    Given the replay customer of task "renew-first"
    When the agent greets the customer
    Then the customer says line 1 of the script
    And the conversation goes on

  Scenario: B019.5 The replay customer reads its own card when the script says so
    Given the replay customer of task "card-cancel-hold"
    When the agent asks for the member number after line 1
    Then the customer calls "read_library_card" on the customer side
    And once its result is in the transcript, the customer says line 2 of the script

  Scenario: B019.5 The replay customer ends after its last line
    Given the replay customer of task "hold-swap"
    When the agent answers every line of the script
    Then only the reply with the last line ends the conversation, with reason "stop"

  Scenario: B019.7 The standalone server changes the file as the in-process step changes the state
    Given a database file holding the start state of task "hold-swap"
    And the pack's MCP server running standalone on that file
    When every gold call of the task is made over MCP
    Then the file's tables equal the state after the same calls stepped in process

  Scenario: B019.13 Gold acts only on the account of the customer at the desk
    Given every task in the catalogue
    Then every write in its gold names the member on the customer's card

  Scenario: B019.13 A two-line task is solvable before the agent's first reply
    Given every task whose script has two lines
    Then every member its gold looks up is named in the customer's first line

  Scenario: B019.13 A second identifier comes in a later line
    Given every task whose gold finds the member by a shared name or by the customer's card
    Then the script has at least three moves
    And the identifier the gold acts on is given in a line after the first

  Scenario: B019.14 The catalogue grows to 32 tasks and keeps the original eight
    Given every task in the catalogue
    Then it holds 32 tasks, 21 train and 11 test
    And the original eight tasks and their start states are unchanged
    And each split covers every write tool and a refusal with no write
    And refusals with no write are at most one task in eight
