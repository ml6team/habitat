Feature: A person seeds, checks, exports and imports the organisation map
  `habitat organisation` prints or writes the seed, checks the written document, exports its
  roles and steps as BPMN 2.0.2 and imports them back through the strict gate; the baseline's
  configuration names the written document. Design note 110.

  Scenario: B110.5 The seed, written once, checks clean and is then a person's
    Given a copy of the reference workspace without an organisation document
    When "habitat organisation seed --write" runs
    Then constitution/organisation.yaml exists and "habitat organisation check" passes
    And running "habitat organisation seed --write" again is refused and changes nothing

  Scenario: B110.2 A written document that breaks an invariant fails the check
    Given a copy of the reference workspace whose organisation gives retail's supervisor a step without a packet
    When "habitat organisation check" runs
    Then it fails naming "checker_evidence_from_record"

  Scenario: B110.6 Export and import through BPMN keep the document
    Given a copy of the reference workspace with its seed written
    When its organisation is exported to BPMN and the file imported back
    Then the imported document equals the written one

  Scenario: B110.7 The baseline's configuration names the written document
    Given a copy of the reference workspace without an organisation document
    Then the baseline's organisation field is the organisation file's digest, as before
    When "habitat organisation seed --write" runs
    Then the baseline's organisation field is the written document's digest
