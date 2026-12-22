Feature: The gateway's Google credentials reach agentgateway's container only
  On the Fast profile the local agentgateway calls Google Cloud's eu endpoint as the
  gateway's service account, with impersonated application default credentials kept in
  their own gcloud directory, outside the repository. compose.fast.yaml mounts them into
  agentgateway alone; every other service reaches models only through the gateway with its
  virtual key. Design note 089.

  Background:
    Given the compose stack with compose.fast.yaml

  Scenario: B089.6 Only agentgateway holds the credentials
    Then only "agentgateway" lists the "gcp-adc" secret
    And only "agentgateway" sets "GOOGLE_APPLICATION_CREDENTIALS", to "/run/secrets/gcp-adc"
    And no service mounts a gcloud directory

  Scenario: B089.7 The credentials file is outside the repository
    Then the "gcp-adc" secret's file is built from HABITAT_ADC_FILE or HOME, never a path in the checkout
    And its default is under ".config/habitat/gcloud"

  Scenario: B089.8 The renderer gets the project id, and no service gets another Google variable
    Then "gateway-config" requires "GOOGLE_CLOUD_PROJECT"
    And no service but "gateway-config" and "agentgateway" sets a variable starting "GOOGLE_" or "CLOUDSDK_"

  Scenario: B089.9 make up adds the override for the Fast profile only
    Then the Makefile's stack files add compose.fast.yaml when PROFILE is "fast"
    And not for the profiles "local_fast", "test" and "stub"
