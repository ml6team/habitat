Feature: The organisation's roles and steps travel as BPMN 2.0.2
  One process per unit with a lane per role, a task per step, a sequence flow per `after`,
  an exclusive gateway with the condition before a conditional step and packets as data
  objects; importing the export gives the same roles and steps. Design note 110 §5.

  Scenario: B110.6 Export then import gives the same roles and steps
    Given an organisation whose retail unit has an intake step, a resolution after it and an approval when "refund_eur > limits.refund_eur"
    When it is exported to BPMN and imported back
    Then retail's roles and steps are equal to the document's
    And the export has a lane per role, a task per step and a sequence flow per "after"
    And an exclusive gateway with the condition "refund_eur > limits.refund_eur" comes before the approval
    And the approval's packet appears as a data object it reads
