Feature: Tools read as the workspace's policy titles them, and a person's checks as its maps say
  A tool has a title and a kind in the workspace's verification policy and nowhere else, so
  a line says whether a call can be undone only where the policy names its tool. Who checks
  each kind of step is read from the verification maps stored for an experiment's runs.
  Design note 150 §6; note 147, check 5.

  Scenario: B147.8 Without a policy a call is its tool's own name and makes no claim
    Given the recorded experiment served with no verification policy
    When the tools are asked
    Then there is none
    When a case's actions and a session's calls are asked
    Then each action is the tool's own name with its arguments, with no title
    And none says whether it can be undone
    And an agent's tools are named with no title and no kind

  Scenario: B147.24 With a policy a call is its tool's title, and cannot be undone exactly when its kind says so
    Given the recorded experiment served with the workspace's verification policy
    When the tools are asked
    Then each department's tools have the policy's titles and kinds
    When a case's actions and a session's calls are asked
    Then each action of a tool the policy names is its title with its main arguments
    And it can be undone unless its kind is an irreversible write

  Scenario: Who checks each kind of step is read from the experiment's verification maps
    Given the recorded experiment served with the workspace's verification policy
    When the verification change is asked
    Then the answer is 404
    Given verification maps stored for the baseline condition and for the latest learning loop
    When the verification change is asked
    Then it names both runs and has a row per kind of step, with its check at the baseline condition and now
    And only the row whose check differs is marked changed
    And the experiment says where a person is asked now against the baseline condition
    When the verification change of an experiment that is not on record is asked
    Then the answer is 404

  Scenario: With one map the change has one side and the experiment says nothing of people
    Given the recorded experiment served with the workspace's verification policy
    And a verification map stored for the baseline condition alone
    When the verification change is asked
    Then every row has its check at the baseline condition and none now
    And the experiment says nothing of people
