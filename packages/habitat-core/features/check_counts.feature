Feature: A check counts its parts
  A component check may say how many of its parts were met: τ's ENV_ASSERTION its assertions,
  ACTION its gold actions, COMMUNICATE its items to tell. A check with no parts holds no
  counts, never 0 of 0, and a check without counts reads, serialises and hashes as it did
  before. Counts never decide a verdict. Pure. Design note 175, part A (A1, A2).

  # --- What must not happen, first -----------------------------------------------------------

  Scenario Outline: B175.1 Counts that cannot be read are refused when the check is built
    When a check is built with <counts>
    Then it is refused because "<why>"

    Examples:
      | counts             | why                                |
      | met 1 and no total | a check holds both counts or neither |
      | total 2 and no met | a check holds both counts or neither |
      | met 0 of 0         | greater than or equal to 1         |
      | met 3 of 2         | met 3 is more than total 2         |
      | met -1 of 2        | greater than or equal to 0         |

  Scenario: B175.2 A check without counts serialises and hashes as before
    Given an episode's grade whose checks hold no counts
    Then each check serialises as its name, whether it passed and its detail, and nothing else
    And the grade event's hash is the one recorded before counts existed

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.1 A check with counts carries them
    When a check is built with met 2 of 3
    Then it serialises with met 2 and total 3
