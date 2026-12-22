Feature: Without a variant in its band, an environment search proposes its usable variant nearest the band
  Every learning loop's environment step must propose a change (design note 144 §9), so a
  search whose curriculum is empty may fall back to its usable variants: the most learnable
  first, then the posterior mean nearest the band of learnability, then the candidate's id.
  An unsolvable, touched, failed or unplayed variant is never proposed. Design note 144
  (B144.32).

  Scenario: B144.32 No usable variant gives nothing to propose
    Given scored variants
      | candidate | task | solvable | rollouts | passes | touches | errors |
      | unsolved  | t1   | no       | 4        | 2      | 0       | 0      |
      | touched   | t1   | yes      | 4        | 2      | 1       | 0      |
      | errored   | t1   | yes      | 4        | 2      | 0       | 1      |
      | unplayed  | t2   | yes      | 0        | 0      | 0       | 0      |
    When the nearest variant to the band of 0.3 to 0.7 is drawn, keeping 1
    Then nothing is proposed

  Scenario: B144.32 The most learnable usable variant comes first
    Given scored variants
      | candidate | task | solvable | rollouts | passes | touches | errors |
      | easy      | t1   | yes      | 4        | 4      | 0       | 0      |
      | nearly    | t2   | yes      | 8        | 7      | 0       | 0      |
      | hard      | t1   | yes      | 4        | 0      | 0       | 0      |
      | unsolved  | t1   | no       | 4        | 2      | 0       | 0      |
    When the nearest variant to the band of 0.3 to 0.7 is drawn, keeping 1
    Then the proposal is nearly
    And the curriculum in that band is empty

  Scenario: B144.32 Of equally learnable variants, the posterior mean nearest the band comes first, then the id
    Given scored variants
      | candidate | task | solvable | rollouts | passes | touches | errors |
      | easy-b    | t1   | yes      | 4        | 4      | 0       | 0      |
      | easy-a    | t1   | yes      | 4        | 4      | 0       | 0      |
      | hard      | t1   | yes      | 4        | 0      | 0       | 0      |
    When the nearest variant to the band of 0.2 to 0.6 is drawn, keeping 3
    Then the proposals are hard, easy-a and easy-b, in that order
