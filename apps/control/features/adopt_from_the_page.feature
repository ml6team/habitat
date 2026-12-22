Feature: Adopting a baseline version from the page (note 119 and 055 amendments, 21 Oct 2026)
  A person adopts a baseline from the UI. A live control with the decisions token takes a
  person's adoption at POST /api/baselines/{name}/adopt, as the Gate takes an approval: the
  token's holder is the person recorded. A replay, or a control without the token, refuses it.

  Scenario: B119.25 A replay, a missing token or another token adopts nothing
    Given a replay of a log
    When the page posts an adoption of commerce
    Then it is refused as read-only
    Given a live control holding the decisions token
    When the page posts an adoption of commerce without the token, and with another
    Then both are refused as needing the person's token, and nothing was adopted

  Scenario: B119.25 An unknown lineage, or an adoption the rules refuse, is refused with the reason
    Given a live control holding the decisions token
    When the page posts an adoption of a lineage the workspace does not have
    Then it is refused as not found
    When the adoption is refused by the baseline's rules
    Then the page gets the reason, as a conflict

  Scenario: B119.26 The person holding the token adopts the next version
    Given a live control holding the decisions token
    When the page posts an adoption of commerce with reason new_scan and a note, with the token
    Then the version was adopted by the token's holder, with the reason and the note
