Feature: The stage is served at its own address (design note 145 §2e)
  The static export writes each page as `<name>.html`; the control app serves `/stage` from
  `stage.html`, so the stage opens at /stage on a replay and on a live floor alike.

  Scenario: B145.24 a page path that is no file is not served from another page
    Given replay is serving a built frontend that holds a stage page
    When "/nothing-here" is requested
    Then the answer is 404

  Scenario: B145.24 the stage opens at /stage
    Given replay is serving a built frontend that holds a stage page
    When "/stage" is requested
    Then the stage page is served
