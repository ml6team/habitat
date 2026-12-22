Feature: Cases, Agent and Decisions per learning loop (design note 153)
  One loop selection in the address (`?loop=`), picked in the top bar's dropdown next to the
  experiment's title, and stepped round a ring with Previous and Next beside each page's heading
  or with the left and right arrows. No loop is each page's overview; a loop is its home.

  Scenario: B153.1 choosing a loop only reads
    Given Cases, Agent or Decisions
    When the dropdown, Previous, Next or an arrow key is used
    Then the page has sent only GET requests

  Scenario: B153.2 an arrow key in a field, or with a modifier, does not change the loop
    Given focus in the dropdown, or a modifier held
    When an arrow key is pressed
    Then the loop selection is unchanged

  Scenario: B153.3 picking another experiment drops the loop
    Given a loop selected
    When another experiment is picked
    Then the address has no loop

  Scenario: B153.4 no loop is the overview
    Given a page with no loop in its address
    Then the dropdown reads "All loops"

  Scenario: B153.5 the dropdown names every loop
    Given the dropdown of an experiment of a baseline condition and four learning loops
    Then it lists "All loops", "The baseline condition" and "Learning loop 1: Dev, the Airline" to "Learning loop 4: Dev, the Airline"
    And a run that recorded the chain's stop is listed as "The final checkpoint"

  Scenario: B153.6 Previous, Next and the arrows go round a ring
    Given Cases with no loop
    When Next is pressed
    Then the baseline condition is selected
    When the right arrow is pressed
    Then learning loop 1 is selected
    When Previous is pressed twice
    Then no loop is selected
    When the left arrow is pressed
    Then the last loop is selected

  Scenario: B153.7 the selection is carried from view to view
    Given learning loop 2 selected on Cases
    When Agent is opened from the top bar
    Then learning loop 2 is selected there

  Scenario: B153.8 on the map the dropdown moves the playhead
    Given the map of an experiment
    When learning loop 2 is picked in the dropdown
    Then the playhead is at the start of learning loop 2, and the dropdown names it

  Scenario: B153.9 Cases' overview has a row per run of the processes
    Given Cases with no loop
    Then it shows one row of marks per run of the processes, in order, with its counts

  Scenario: B153.10 a loop's home shows before and after, fixed and broke
    Given Cases with a learning loop that adopted
    Then it shows the rows before and after over the same cases
    And the cases it fixed and broke, paired by journey
    And the list holds that loop's cases

  Scenario: B153.11 the agents landing page
    Given Agent with no agent and no loop
    Then every agent is listed by department with its version now, its latest change and loop, and its visits
    When an agent's row is opened
    Then that agent's page is shown

  Scenario: B153.12 an agent's loop home
    Given Agent with learning loop 3 selected
    Then it names the loop's agent's version at the start and at the end, and each step in words

  Scenario: B153.13 an agent's versions
    Given an agent's page
    Then its versions are listed newest first, each with its loop, its change, its evidence and its visits before and after

  Scenario: B153.15 Decisions' overview lists each loop's decision
    Given Decisions with no loop
    Then each learning loop's decision is listed, newest first, with who decided

  Scenario: B153.16 Decisions in a loop
    Given Decisions with learning loop 1 selected
    Then each step's gate is listed with its outcome, then the adoption with who adopted

  Scenario: B153.17 the landing page never waits for ever
    Given an experiment whose newest row is the final checkpoint
    When Agent opens with no agent
    Then the landing page is shown
