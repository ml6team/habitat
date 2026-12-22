Feature: A journey's visit: the customer's agent, its notes and its handover note
  A journey is played visit by visit (design note 127). On a visit the env runtime builds the
  pack's simulated customer with the notes the customer's agent wrote on earlier visits, and
  when the session closes the customer writes the next note, on its own model role, recorded
  on the episode's record. A task derived from a sealed task is sealed too.

  Scenario: B127.3 A visit needs a customer that takes handover notes
    Given a pack whose customer takes no notes
    When a visit opens on a train task with the notes "At the Shop: returned order o1."
    Then the visit is refused naming "handover notes"

  Scenario: B127.3 A visit's customer gets the notes and writes its handover note at the close
    Given a pack whose customer takes notes
    When a visit opens on a train task with the notes "At the Shop: returned order o1."
    And the session closes
    Then the customer was built with the notes "At the Shop: returned order o1."
    And the record's customer note is "Booked a bag on reservation r1."
    And the note's model call is counted on the customer's role

  Scenario: B127.3 An ordinary session's record has no customer note
    Given a pack whose customer takes notes
    When a session opens on a train task with a simulated customer
    And the session closes
    Then the customer was built without notes
    And the record has no customer note

  Scenario: B127.7 A task derived from a sealed task is sealed; one derived from a train task is not
    Given a pack whose customer takes notes
    Then the sealed task's derived form "t2~pabc" is sealed
    And the train task's derived form "t1~pabc" is not
