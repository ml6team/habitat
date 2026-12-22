Feature: The coding agent behind GEPA's reflection seam
  The harness round's `bundle` component is proposed by a small agent loop on the role
  `reflect.code`: a read-only workspace of train evidence, a draft directory, a static check, a
  submission; no shell and no execution. Every model call is admitted on the meter. The real
  GEPA engine runs against a scripted job API and a scripted coding model. Design note 109 §1,
  §5, §7.

  Scenario: B109.3 The workspace holds only train evidence of harness-code clusters
    Given a harness round whose job results include train and validation episodes
    And clusters routed to harness code and to the context
    When the coding agent's workspace is built
    Then it holds the harness-code clusters' train traces, the people's suites, the parent's plugins and the earlier candidates
    And no validation trace, no context cluster, no reward file and no sealed property

  Scenario: B109.4 Writes outside the draft directory are refused
    Given a coding model that writes "bundle/argument_repair/plugin.py"
    When the loop runs
    Then the write is refused and the bundle is unchanged

  Scenario: B109.4 A draft that fails the check cannot be submitted
    Given a coding model that drafts a plugin importing "os" and submits it
    When the loop runs
    Then the submission is refused with the check's problems
    And the loop answers the parent's bundle unchanged

  Scenario: B109.4 The loop ends after 8 turns, every call admitted
    Given a coding model that only ever lists files
    When the loop runs
    Then it ends after 8 model calls
    And each call was admitted on the meter under "reflect.code"

  Scenario: B109.12 A guard for a write_without_lookup cluster becomes the round's best
    Given a harness round with a scripted job API on which cancelling before a lookup fails
    And a scripted coding model that drafts "lookup_before_write" for that cluster and submits it
    When the real GEPA engine runs the round
    Then the bundle child climbed the ladder through the job API
    And it was admitted on a second minibatch disjoint from the first
    And it is the round's best
    And the round reports every cluster with its surface

  Scenario: B131.8 A round that searches code walks its components in the request's order
    Then a request naming the components settings, bundle walks settings first
    And a request naming no components walks the bundle first
