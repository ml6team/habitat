Feature: A loop of the harness starts only on a learn service of the same contract
  Control and the learn service each hold their image's copy of the harness's records. Where
  the copies differ an ask is refused, and a loop that found out late wrote no memory. So
  control compares the contract's digest with the one learn states before anything is played.
  Design note 159, "Control and learn hold the same harness contract".

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.113 A learn service of another contract fails the loop before anything is played
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for kai, dev
    And a learn service that states another harness contract
    When the first loop of the harness is run
    Then the loop fails, naming both digests and saying "rebuild learn with control"
    And nothing was played and no agent was asked

  Scenario: B159.113 A learn service that states no contract fails the loop the same way
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for kai, dev
    And a learn service that states no harness contract
    When the first loop of the harness is run
    Then the loop fails, naming both digests and saying "rebuild learn with control"
    And nothing was played and no agent was asked

  Scenario Outline: B159.113 The stack's port reads what the learn service states
    Given a learn service whose answer at the contract's path <states>
    When the stack's port compares the harness contract
    Then it reports <problem>

    Examples:
      | states                         | problem                           |
      | holds control's digest         | no problem                        |
      | holds another digest           | a problem naming both digests     |
      | holds no digest                | a problem naming both digests     |
      | cannot be asked                | a problem saying it did not answer |

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B159.114 A learn service of the same contract lets the loop go on
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for kai, dev
    When the first loop of the harness is run
    Then the loop ends with its finding, and its log holds no word of the contract

  Scenario: B159.117 The checked-out contract is the recorded one
    Given the recorded digest of the harness contract
    Then the digest of the checked-out contract equals it, or the failure says to record it and rebuild control and learn
