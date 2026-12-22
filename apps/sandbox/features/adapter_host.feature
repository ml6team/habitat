Feature: The sandbox runs an adapter on groups of records
  The worker's `adapter` entry point checks the adapter's source again with the shared rules,
  runs `adapt` with restricted builtins and views of the listed modules, on each group twice,
  records which fields of each record were read, and stops a group at its limits. It answers
  with items, reads and findings as data, never with anything the adapter reached outside.
  Design note 163 §3 and §6.

  Scenario Outline: B163.2 An adapter that reaches a file, a socket or the environment is ended as a violation
    Given an adapter whose adapt <reaches>
    When the worker runs it on one group
    Then the answer is a violation naming the rule and the line
    And the answer holds no items

    Examples:
      | reaches                                  |
      | opens the file /etc/hostname             |
      | imports socket through __import__        |
      | reads os.environ through a class's bases |

  Scenario: B163.5 An adapter whose items differ between two calls is caught
    Given an adapter that counts its calls in a module-level list and puts the count on its span
    When the worker runs it on two groups
    Then determinism fails for both groups, each named by its key

  Scenario: B163.5 A deterministic adapter passes determinism
    Given an adapter that makes one span per record
    When the worker runs it on two groups
    Then determinism holds for both groups

  Scenario: The worker records the fields an adapter read
    Given an adapter that makes one span per record from its id and name only
    When the worker runs it on one group
    Then the reads of every record are id and name

  Scenario: Iterating a whole record counts all its fields as read
    Given an adapter that copies every field of a record into its attributes
    When the worker runs it on one group
    Then the reads of every record are all its fields

  Scenario Outline: B163.13 A group over a limit is stopped and named
    Given an adapter that <exceeds> on the group "g-2"
    When the worker runs it on three groups with the limits <limits>
    Then the answer names the group "g-2" as over the limit "<limit>"
    And no items are returned for the group "g-2"

    Examples:
      | exceeds                     | limits                    | limit   |
      | loops forever               | of 1 second of CPU        | cpu     |
      | builds a list of 400 MiB    | of 256 MiB of memory      | memory  |
      | returns 5000 small spans    | of 1 MiB of items         | items   |

  Scenario: B163.13 A group with more records than the limit is not run
    Given an adapter that makes one span per record
    When the worker runs it on a group of 50001 records
    Then the answer names the group as over the limit "records"

  @docker
  Scenario: B163.2 Under the runtime, the adapter's container has no network and leaves nothing behind
    Given an adapter that makes one span per record
    When it is run through the runner's adapter entry point
    Then the items come back
    And the container no longer exists
