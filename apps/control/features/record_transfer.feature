Feature: Export, import, verify and rebuild of the record
  An export is a directory of format 1; an import verifies every log before writing anything.
  The same commands work on whatever store holds the record. Design note 150 §8.

  Scenario: B150.10 An export whose log's chain is broken is not imported
    Given an export of a run whose second event was changed after it was exported
    When it is imported into an empty store
    Then the import refuses it, naming the break
    And the store holds no run, no archive and no artefact

  Scenario: B150.10 A run already stored with another head is refused, and nothing of it is written
    Given a store that holds a run with the same name and other events
    And a data volume with that run and a second run
    When the data volume is imported
    Then the import refuses the first run, saying it is stored with another head
    And the stored run is as it was, with none of the refused run's archives or reports
    And the second run is imported

  Scenario: B150.10 A run already stored with the same head is skipped
    Given a data volume with a run, imported once
    When the data volume is imported again
    Then the run is skipped and the store is as it was

  Scenario: B150.9 A changed row is found when the run is exported
    Given a store whose run had its second event changed outside it
    When the run is exported
    Then the export refuses it, naming the break, and writes no export

  Scenario: B150.31 A run's directory is imported with everything it holds
    Given a run's directory in a data volume, with its archive, artefacts, lab report, old meter records and a round's ledger
    When the run's directory is imported into an empty store
    Then its log, archive, artefacts and reports are stored and every hash checks
    And an export of it holds the source's log, archive and artefacts byte for byte

  @checkout
  Scenario: B150.31 An export is imported and exported again unchanged
    Given an export of a baseline condition and a learning loop with their spans
    When it is imported into an empty store and the experiment is exported from it
    Then the second export's manifest names the experiment, its runs in order and the same counts
    And every file of the second export equals the first's, byte for byte

  Scenario: B150.31 An experiment exports its baseline condition and every loop
    Given a store with a baseline condition, a learning loop and a run of no experiment
    When the experiment is exported
    Then the export holds the baseline condition's and the loop's runs and not the other

  Scenario: Note 150 §8 An export without its spans says so
    Given a store with a run that has spans in the trace record
    When the run is exported without its spans
    Then the export holds no span file and its manifest says spans are not in it
    And loaded again its trace record is not recorded

  Scenario: B150.16 A recorded log without case fields gets its cases when it is imported
    Given a recorded log whose episodes name no case
    When it is imported into an empty store
    Then every episode has a case by the log's rule and a journey's visits share one
    And the derived tables give every episode that case and each journey played one case

  Scenario: Note 150 §8 The commands work on the file store
    Given a data volume with two runs as the file store
    When "habitat export" is run for one of them
    Then the export loads again with that run's log, byte for byte
    When "habitat db verify" is run
    Then it says 2 runs were verified and none is broken
    When a line of one log is changed and "habitat db verify" is run again
    Then it exits 1, naming the broken run
    When "habitat import" is run with the export
    Then it exits 1, saying the file store takes no import
