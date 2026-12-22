Feature: The stack runs its gateway's profile
  The gateway in the stack routes models for the profile it was rendered for. Control in the
  stack refuses work on those models under another profile, so no episode is labelled with a
  profile whose models did not answer it. Design note 101.

  Scenario Outline: B101.1 A job on the gateway's models under another profile is refused at submission
    Given a stack whose gateway was rendered for the "test" profile
    When <job> is submitted under the "local_fast" profile
    Then it is refused with exit 2, naming the "test" and "local_fast" profiles
    And nothing is queued

    Examples:
      | job                       |
      | a live town day           |
      | an experiment             |
      | a layer experiment        |
      | a person on its personas  |

  Scenario Outline: B101.2 A command on the gateway's models under another profile stops before any model call
    Given a stack whose gateway was rendered for the "test" profile
    When <command> runs under the "local_fast" profile
    Then it is refused with exit 2, naming the "test" and "local_fast" profiles
    And the run records nothing

    Examples:
      | command                    |
      | an episode                 |

  Scenario: B101.3 A render record that cannot be read is refused
    Given a stack whose gateway render record reads "not json"
    When a layer experiment is submitted under the "test" profile
    Then it is refused with exit 2, naming the render record and how to re-render it
    And nothing is queued

  Scenario Outline: B101.4 A job under the gateway's own profile is queued
    Given a stack whose gateway was rendered for the "test" profile
    When <job> is submitted under the "test" profile
    Then it is queued

    Examples:
      | job                       |
      | a live town day           |
      | a layer experiment        |
      | a person on its personas  |

  Scenario Outline: B101.5 Work that calls no model through the gateway is queued under any profile
    Given a stack whose gateway was rendered for the "test" profile
    When <job> is submitted under the "local_fast" profile
    Then it is queued

    Examples:
      | job                            |
      | a synthetic town day           |
      | the scripted person            |
      | a live town day with --direct  |

  Scenario Outline: B101.6 Outside the stack, or without a record, nothing is compared
    Given <where>
    When a layer experiment is submitted under the "local_fast" profile
    Then it is queued

    Examples:
      | where                                                           |
      | a native run whose gateway was rendered for the "test" profile  |
      | a stack whose gateway was rendered before the record existed    |

  Scenario: B101.7 The render records its profile beside the keys
    When the gateway is rendered for the "local_fast" profile
    Then a render record beside the keys file names the "local_fast" profile
