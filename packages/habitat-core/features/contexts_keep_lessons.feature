Feature: Contexts recorded with lessons load unchanged after the lessons writer is gone
  Note 121 removes the lessons writer, not the lessons a context already holds. A context
  artefact recorded with lessons keeps its digest and its lessons, so every recorded run
  still replays. Pure functions on stored artefacts. Design notes 020 and 121.

  Scenario: B121.8 A context recorded with lessons keeps its digest and its lessons
    Given a context artefact recorded before note 121 with 3 lessons
    When it is loaded and its id is computed
    Then its id equals the recorded one
    And it holds the same 3 lessons
