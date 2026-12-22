Feature: An agent is served across an experiment's learning loops
  The Agent page reads one projection: who the agent is, how many of its last cases ended
  right against the baseline condition, its changes with the loop that decided each, where
  it still fails, and what it is told, with the lines a change added marked by their loop.
  Design note 150 §6.

  Scenario: B150.11 An agent or an experiment that is not on record is refused
    Given the recorded experiment with four learning loops
    When an agent the experiment does not name is asked
    Then the answer is 404
    When an agent is asked of an experiment that is not on record
    Then the answer is 404

  Scenario: B150.41 An agent's new lines of instructions name the loop that added them
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then its instructions are numbered lines of what it is told as it stands
    And the lines its first loop's adopted instructions added say loop 1
    And the lines it started with name no loop

  Scenario: B150.41 An agent's failures count by located kind and tool, the rest as not located
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then its failures are bars by located kind and tool, most first, each with its tool's title
    And the bars and the count not located sum to its failed steps in its last cases
    Given the same record without the visits' located failures or the archives' located turns
    When that agent's failures are counted
    Then every failed step counts as not located and there is no bar

  Scenario: B150.41 An agent asks nobody unless the workspace declares a control for its role
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then it asks nobody
    Given an organisation document with a control on its role's actions
    When the agent the first and third loops changed is asked
    Then it asks the role the control names, above its limit, and no person is named

  Scenario: An agent's headline, changes and model are the record's
    Given the recorded experiment with four learning loops
    When the agent the first and third loops changed is asked
    Then its headline counts its steps in its last cases and at the baseline condition
    And its last cases are its cases in the runs of the processes, newest first
    And its changes are listed newest first, each adopted or tried with its loop, and the start last
    And its model is the option its latest adopted model change put it on
    And no run is live, so it is doing nothing now

  Scenario: Without a named experiment the default one answers
    Given the recorded experiment with four learning loops
    When an agent is asked with no experiment named
    Then the answer is the same as with the recorded experiment named
