Feature: A variant's customer style reaches the pack's simulated customer
  The env runtime hands a variant's customer style to the pack's `counterpart`, which adds it
  to the simulated customer's instructions; a pack whose customer takes no style refuses a
  styled variant, and a variant without a style builds the customer as before. Design note
  122 §4, "Part 4 as built".

  Scenario: B122.9 A pack whose customer takes no style refuses a styled variant
    Given a pack whose customer takes no style
    And a variant of a train task with the customer style "Vague; answers with questions."
    When a session opens on the variant with a simulated customer
    Then it is refused naming "style"
    And no customer was built

  Scenario: B122.10 The pack's customer receives the variant's style
    Given a pack whose customer takes a style
    And a variant of a train task with the customer style "Impatient; answers in short sentences."
    When a session opens on the variant with a simulated customer
    Then the customer was built with the style "Impatient; answers in short sentences."

  Scenario: B122.10 Without a style the customer is built as before
    Given a pack whose customer takes a style
    And a variant of a train task with a patience of 3 and no style
    When a session opens on the variant with a simulated customer
    Then the customer was built without a style
