Feature: The diagnostic agent reviews a record against the data
  A review is the diagnostic agent's second contract: a run of its own that is given one
  diagnosis or plan as it was recorded, never its author's trajectory, and the reading tools.
  It counts the class itself, looks for cases the cause does not explain and checks the other
  diagnoses for one it repeats, and answers supported, not supported or a duplicate of a named
  record, with reasons. The models are scripted and the tools in-process. Design note 159,
  "How steps 4 and 5 are built".

  Scenario Outline: B159.92 A review that cannot be read as one is refused with the reason
    Given a review ask for a diagnosis, with one other diagnosis
    When the submitted review <review> is read
    Then the review is refused because "<reason>"

    Examples:
      | review                                    | reason                                                 |
      | that is a text                            | the review is not an object                            |
      | with the verdict "maybe"                  | the verdict 'maybe' is not one of supported, not_supported, duplicate |
      | with no verdict                           | the verdict None is not one of                         |
      | with no reasons                           | a review gives its reasons                             |
      | that is a duplicate of no record          | a duplicate names one of the other records by its id   |
      | that is a duplicate of an unknown record  | 'sha256:unknown' is none of them                       |
      | that is a duplicate of itself             | a duplicate names one of the other records by its id   |
      | that is a duplicate by the class's words  | 'late refunds' is none of them                         |
      | that is supported and names a duplicate   | a review that is supported names no duplicate          |

  Scenario: B159.92 A diagnostic agent that fails answers an error and no verdict
    Given a review ask for a diagnosis, with one other diagnosis
    And a reviewer whose model cannot be reached
    When the review is asked for
    Then the review answer's error names the failure
    And the review answer holds no verdict

  Scenario: B159.92 A duplicate of a record the ask does not list is an error and no verdict
    Given a review ask for a diagnosis, with one other diagnosis
    And a reviewer scripted to submit a duplicate of "sha256:unknown"
    When the review is asked for
    Then the review answer's error says "the review was refused: a duplicate names one of the other records by its id"
    And the review answer holds no verdict

  Scenario: B159.92 The reviewer counts the class itself and answers supported, with reasons
    Given a review ask for a diagnosis, with one other diagnosis
    And a tool "traces_query" that counts the class
    And a reviewer scripted to count the class and submit "supported"
    When the review is asked for
    Then the review answer has no error
    And the verdict is "supported" with the agent's reasons and no duplicate
    And the class's query was run from the interpreter
    And the review answer reports 2 iterations and its usage

  Scenario: B159.92 The reviewer answers not supported, with reasons
    Given a review ask for a diagnosis, with one other diagnosis
    And a reviewer scripted to submit "not_supported"
    When the review is asked for
    Then the verdict is "not_supported" with the agent's reasons and no duplicate

  Scenario: B159.92 The reviewer names the other diagnosis it duplicates
    Given a review ask for a diagnosis, with one other diagnosis
    And a reviewer scripted to submit a duplicate of the other diagnosis
    When the review is asked for
    Then the review answer has no error
    And the verdict is "duplicate" of the other diagnosis

  Scenario: B159.92 The reviewer is given the record's content and not its author's trajectory
    Given a review ask for a diagnosis, with one other diagnosis
    And a reviewer scripted to submit "not_supported"
    When the review is asked for
    Then the reviewer was given the record's id, its kind, its content as recorded and the other diagnoses
    And nothing else of the ask reaches it, and no ask has a field for a trajectory
    And its instructions say to count the class itself, to look for cases the cause does not explain and to check for a duplicate

  Scenario: B159.92 The service answers a review ask as control posts it
    Given a review ask for a diagnosis, with one other diagnosis
    When control's review ask with the two models and the caps is posted to "/review"
    Then the answer is 200 and is what the review's run returned

  # --- Design note 174 (B174.3): reasons given as a list ---------------------------------------

  Scenario Outline: B174.3 Reasons given as a list are refused unless they hold a text
    Given a review ask for a diagnosis, with one other diagnosis
    When the submitted review <review> is read
    Then the review is refused because "a review gives its reasons"

    Examples:
      | review                                  |
      | with an empty list of reasons           |
      | with a list of blank reasons            |
      | with a list of reasons holding a number |

  Scenario: B174.3 Reasons given as a list of texts are read one to a line
    Given a review ask for a diagnosis, with one other diagnosis
    When the submitted review with a list of reasons is read
    Then the review is read as "supported" with its reasons one to a line
