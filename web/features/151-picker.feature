Feature: Picking an experiment (design note 151 §2)
  The experiment's title in the top bar opens the list of experiments control serves; picking
  one shows it in the same view, and every link keeps it. With one experiment the title is
  plain text.

  Scenario: B151.9 with one experiment the title is not a menu
    Given control serves one experiment
    When a workbench page is opened
    Then the top bar shows the experiment's title as plain text, with nothing to open

  Scenario: B151.8 with two experiments the title opens the list, and picking one keeps the view
    Given control serves two experiments, one of them running
    When the top bar's title is opened
    Then it lists every experiment with its title, its learning loops and when it last changed
    And the running one says so, and the shown one is marked
    When another experiment is picked
    Then the same view shows that experiment, the rest of the address unchanged
    And every link of the top bar keeps it
    And Escape closes the list
