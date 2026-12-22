Feature: CI checks every project and builds every image's test stage
  The workflow runs the offline suite of every Python project and builds each app's `test`
  stage, which runs its suite inside the image it ships in. Design note 066; the trainer and
  its CPU torch job went with owned model training (note 121).

  Scenario: B066.2 Every project is checked by a CI job
    When the CI workflow is read
    Then every project the check script discovers is checked by a job

  Scenario: B066.2 Every image's test stage is built by a CI job
    When the CI workflow is read
    Then every app whose Dockerfile has a test stage is built by a job

  Scenario: B066.7 A test stage builds without leaving an image behind
    When the container test target is read
    Then it builds only test stages, to the build cache
    And the image test of the repository checks builds to the build cache too
