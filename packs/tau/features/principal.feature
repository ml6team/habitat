Feature: One principal across companies, by a renaming that commutes with τ's replay
  A synthetic principal takes the place of each task's acting user in the database, the gold
  and the texts; recognised patterns only, leftovers refuse the task; every transformed task
  replays its gold without an error and commutes with the renaming. Design note 117, part 1.

  Background:
    Given a retail database where "yusuf_rossi_9620" lives at zip "19122" with an order shipped to that address, and another user "mei_rossi_1234"
    And a retail task whose gold finds "Yusuf" "Rossi" at "19122" and exchanges items paid with "credit_card_9513926", saying "You are Yusuf Rossi in zip code 19122."

  Scenario: B117.1 A principal that collides with a user is drawn again
    Given the principal draws "Mei Rossi" at zip "19122" first
    When the principal is drawn for the database
    Then the first draw is refused and the principal is unique by name and zip, and by email

  Scenario: B117.2 A task that still names its acting user is refused with its leftovers
    Given the task's reason for call also says "Yusuf wants it done today"
    When the task is transformed
    Then it is refused listing "Yusuf"
    And nothing is served

  Scenario: B117.2 A task without an acting user is refused
    Given the task's gold looks up no user
    When the task is transformed
    Then it is refused saying it has no acting user

  Scenario: B117.3 The renaming reaches the user's record, references and address copies, nothing else
    When the database is renamed to the principal
    Then the user's record is under the principal's id with the principal's name, email and address
    And the order names the principal's id and carries the principal's address
    And "mei_rossi_1234" is unchanged

  Scenario: B117.4 Gold and texts change only where they name the acting user
    When the task is transformed
    Then the gold's lookup names the principal and the payment method id is unchanged
    And the known info names the principal and nothing else in the texts changed

  Scenario: B117.7 A customer's city and zip in any phrasing become the principal's
    Given the task's known info says "You are Yusuf Rossi, and you live in Philadelphia, PA, 19122. Your zip code is 19122."
    When the task is transformed
    Then the known info names the principal's city, state and zip and never 19122 or Philadelphia

  Scenario: B117.6 A transformation is deterministic and named by its digest
    When the task is transformed twice
    Then the two results are equal and the task id ends with the spec's digest
    And the base task is unchanged

  @tau
  Scenario: B117.5 Every transformable retail and airline task replays and commutes
    When each base task of retail and airline is transformed with one principal
    Then every transformable task's gold replays without an error and commutes with the renaming
    And the transformable share of each domain is reported

  @tau
  Scenario: B111.9 The pack serves the principal set on each task's renamed database
    Given the τ pack for retail and the principal set drawn against retail's and airline's users
    When a principal task is reset and its gold is stepped through the pack
    Then its start state holds the principal and not the acting user
    And the folded digest equals the stepped digest, and gold reaches the replayed gold state
    And the base task of the same id is unchanged and has no principal
