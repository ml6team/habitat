Feature: The harness contract has a digest
  Control and the learn service each hold their own copy of the records an ask of the harness
  carries, and each refuses a field it does not know. The digest of those records' schemas
  tells the two copies apart. Design note 159, "Control and learn hold the same harness
  contract".

  Scenario: B159.115 A field added to a record an ask carries changes the digest
    Given the records of the harness contract
    When a field is added to a record nested in the tracker's ask
    Then the digest differs from the contract's

  Scenario: B159.115 A field's type changed in an answer changes the digest
    Given the records of the harness contract
    When a field of the lab agent's answer changes its type
    Then the digest differs from the contract's

  Scenario: B159.115 A docstring changed does not change the digest
    Given the records of the harness contract
    When a record's docstring is rewritten
    Then the digest equals the contract's

  Scenario: B159.115 The digest is the same each time it is read
    Given the records of the harness contract
    When the digest is read twice
    Then both readings are the same 64 hexadecimal characters

  Scenario: B159.117 The checked-out contract is the recorded one
    Given the recorded digest of the harness contract
    Then the digest of the checked-out contract equals it, or the failure says to record it and rebuild control and learn

  Scenario Outline: B159.113 B159.114 What a learn service's digest means for a loop
    Given control holds the digest "aaaaaaaaaaaaaaaa"
    When the learn service states <theirs>
    Then the loop <may>

    Examples:
      | theirs             | may                                                    |
      | "aaaaaaaaaaaaaaaa" | may start                                              |
      | "bbbbbbbbbbbbbbbb" | may not start, and the reason names both and "rebuild learn with control" |
      | no digest          | may not start, and the reason names both and "rebuild learn with control" |
