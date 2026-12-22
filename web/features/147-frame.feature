Feature: The workbench's frame: five words, one address per view, the same rules on every page (design note 147 §1, §7, §8)
  The app opens on the workbench. The top bar is five words after the product's name: Experiment,
  Cases, Agent, Decisions, Map. What a view shows is in the URL's query. Live and replay are the
  same pages; a replay only reads.

  Scenario: B147.1 a replay only reads
    Given a replay
    When every control of every workbench page is used
    Then the pages send only GET requests
    And no page offers an action on a waiting request

  Scenario: B147.2 no internals and no person's own name on a workbench page
    Given any run
    When a workbench page is shown
    Then no run id, event count, profile name, digest or layer id appears on it
    And a person reads as the environment's word for the role, never a name

  Scenario: B147.3 the honesty label is on every workbench page
    Given a sample or synthetic run
    When a workbench page is shown
    Then its honesty label is on the page in words

  Scenario: B147.9 the top bar is five words, each a link, the current one marked
    Given the top bar on any page
    Then it shows Experiment, Cases, Agent, Decisions and Map, in that order
    And each is a link and the current one is marked
    Given the app's root address
    Then Experiment is shown
    Given /map
    Then the map is shown
    Given /stage
    Then the map for a room is shown, with no top bar, as before

  Scenario: B147.22 the map opens the workbench, and the workbench points back
    Given the map
    When a case on the board is clicked
    Then that case opens in Cases
    When an agent's name tag is clicked
    Then that agent opens in Agent
    When what waits for a person is clicked
    Then Decisions opens
    Given "Show on the map" on a case or an agent
    When it is clicked
    Then the map opens with that case or that agent picked

  Scenario: B147.23 a workbench page holds from 1280 to 1920 wide
    Given a workbench page from 1280 to 1920 wide
    When it is shown
    Then no text overlaps or is cut
    And no text is under 14 px
