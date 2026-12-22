# Google Cloud infrastructure

Terraform for the standalone Google Cloud project that the Fast and Cloud profiles use (design note 010). Phase 0 covers the state bucket, APIs, service accounts, buckets, the image registry, the budget and the gateway. The remaining modules (database, sandbox, observability stack, model endpoints, quotas, platform-native agent services, frontend) arrive with the phases that need them.

**v1 applies less** (design note 089, milestone M2b): the services, IAM, storage and the budget. agentgateway runs in the local compose stack and calls the models as the gateway's service account, whose tokens the operator group may mint (impersonation); its Cloud Run pieces (the configuration secret, the registry, their APIs) are built only with `cloud_gateway = true`, after v1.

**Ownership is split.** Terraform owns infrastructure. Habitat owns run-time artefacts: the rendered gateway configuration, training jobs, adapter uploads and endpoint traffic changes are made by `habitat` during runs, never by Terraform.

## Layout

```
infra/terraform/
  versions.tf               test harness root: `terraform test` runs here
  tests/                    one file per behaviour (B010.x); static_checks.py for B010.2 and B010.8
  bootstrap/                local state; the state bucket and the APIs Terraform needs
  modules/
    project_services/       APIs
    iam/                    one service account per component, project roles, no keys
    storage/                runs, artefacts and constitution buckets with per-bucket IAM
    registry/               Artifact Registry Docker repository
    budget/                 monthly budget, alerts to Pub/Sub
    gateway/                agentgateway on Cloud Run with a tracing sidecar
  envs/experiments/         composes the modules; no logic; GCS backend
```

## What each module provisions, and what it costs idle

Idle means deployed with no traffic and little stored data. Prices are list prices in USD, retrieved from Google's pricing pages on 8 Oct 2026; your billing account's currency and contract may differ. **V** = read on the pricing page, **U** = estimate.

| Module | Provisions | Idle cost |
|---|---|---|
| `bootstrap` | APIs for Terraform; versioned state bucket in the region (deletion policy `PREVENT`) | State files are kilobytes: well under $0.01 a month (U) |
| `project_services` | The APIs the project uses; they stay enabled on destroy | None for enabling APIs (U) |
| `iam` | Service accounts `habitat-{gateway,control,rollout,grader,trainer,frontend}`; logging, tracing and monitoring roles; `roles/aiplatform.user` for the gateway only; no project-wide storage roles and no keys. The operator group may impersonate the gateway's service account (`roles/iam.serviceAccountTokenCreator` on that account alone, note 089) | None |
| `storage` | Buckets `<project>-habitat-{runs,artefacts,constitution}`: EU region, versioned, uniform access, public access prevention enforced. Control writes runs and artefacts; the grader reads them; only the operator group writes the constitution and only the grader reads it | Empty buckets cost nothing. Standard storage is billed per GB-month; the europe-west4 rate is about $0.02 (U: the regional table renders client-side, so check the console's calculator). Cloud Storage's Always Free tier applies only in us-west1, us-central1 and us-east1 (V), so not here. Versioning keeps old object versions, so storage grows with runs |
| `registry` (only with `cloud_gateway`) | Docker repository `habitat` with immutable tags | First 0.5 GiB free per billing account, then $0.000136986 per GiB-hour, about $0.10 per GiB-month (V). A few GiB of images is about $0.20 to $1 a month (U) |
| `budget` | Monthly budget on this project with alerts at 50, 90 and 100% of current spend, published to a Pub/Sub topic whose messages stay in the region | Pub/Sub bills throughput: the first 10 GiB a month is free per billing account, then $40 per TiB (V); budget alerts are a few kilobytes. Budgets themselves: no charge found (U) |
| `gateway` (only with `cloud_gateway`) | Config secret (replicated only in the region) and, once `deploy_gateway = true`, a Cloud Run service with internal ingress, min instances 0, running agentgateway as the gateway's service account and an OpenTelemetry Collector sidecar that exports traces and logs to Cloud Trace and Cloud Logging | Cloud Run charges nothing for idle instances that are not minimum instances (V), and min instances is 0. Secret Manager: 6 active versions free per billing account, then $0.000082192 per version-hour, about $0.06 a month (V); destroy old configuration versions. Trace and log ingestion are billed per use (not checked) |

**Total idle, Phase 0:** under a few dollars a month before stored run data (U). The large idle costs (Langfuse's footprint, GPU endpoints) come with later modules, and GPU endpoints will be off by default.

## Manual steps before the first apply

1. **Project.** Create a project where you hold project-creator rights, and link a billing account. Inside an organisation, its policies apply automatically.
2. **Organisation policies to check** before bootstrap:
   - `gcp.resourceLocations` must allow the chosen EU region.
   - `iam.allowedPolicyMemberDomains` (domain-restricted sharing) must allow the operator group and the Google-managed `billing-budget-alert@system.gserviceaccount.com` publisher on the budget topic. If it blocks the latter, the budget module's topic binding fails.
   - `iam.disableServiceAccountKeyCreation` is compatible: nothing here creates keys.
   - `run.allowedIngress` must allow internal ingress.
3. **People and permissions.** The person applying needs owner-level rights on the project and `roles/billing.costsManager` (or higher) on the billing account for the budget. Create the operator group; it alone writes the constitution bucket.
4. **Credentials.** No key files. Use application default credentials and, for CI later, Workload Identity Federation:
   ```
   gcloud auth application-default login
   gcloud auth application-default set-quota-project <project_id>
   ```
   The local agentgateway gets its own, impersonating the gateway's service account, in a separate gcloud directory so the command above stays yours (note 089): `make fast-credentials GOOGLE_CLOUD_PROJECT=<project_id>`, which runs `terraform output -raw adc_command`'s command.
5. **Models.** Accept partner-model terms in Model Garden (for example Claude on Vertex AI) if a role in `models.yaml` uses one, and confirm each model's availability and quota in the chosen region.

## Commands

```
# 1. Bootstrap, once, with local state.
terraform -chdir=infra/terraform/bootstrap init
terraform -chdir=infra/terraform/bootstrap apply -var project_id=<project_id>

# 2. The experiments environment. For v1 (M2b) this is the only apply: services, IAM,
#    storage, the budget; the gateway runs locally (note 089).
cp infra/terraform/envs/experiments/terraform.tfvars.example infra/terraform/envs/experiments/terraform.tfvars
#    fill in terraform.tfvars (gitignored)
terraform -chdir=infra/terraform/envs/experiments init -backend-config="bucket=<project_id>-tfstate"
terraform -chdir=infra/terraform/envs/experiments apply

# After v1 only: agentgateway on Cloud Run (cloud_gateway = true and both images in
# terraform.tfvars, then apply again).
# 3. Put the gateway image and its configuration in place.
#    Cloud Run pulls from Artifact Registry and Docker Hub only, so mirror agentgateway.
#    crane keeps the multi-architecture index and its digest.
crane copy <agentgateway image@sha256:digest> europe-west4-docker.pkg.dev/<project_id>/habitat/agentgateway:<version>
#    Render the configuration for the cloud profile (design note 003) and add it as a
#    secret version. It holds virtual keys, which is why Terraform never sees it.
gcloud secrets versions add habitat-gateway-config --project <project_id> --data-file <rendered config.yaml>

# 4. Second apply: deploy the gateway.
terraform -chdir=infra/terraform/envs/experiments apply -var deploy_gateway=true

# Tear down. Buckets that hold objects are deleted only with force_destroy.
terraform -chdir=infra/terraform/envs/experiments destroy -var force_destroy=true
```

The state bucket survives `destroy` (`deletion_policy = "PREVENT"`); delete it by hand if the project goes away.

**Constraints the rendered gateway configuration must meet on Cloud Run:**
- **One port.** Cloud Run routes to one port (`container_port`, default 4000), so models, MCP and A2A are served on one listener.
- **Tracing to the sidecar.** Traces go to `localhost:4317`; the sidecar exports them to Cloud Trace.
- **Credentials.** Model access uses the service account's credentials, so there are no Google keys. Any non-Google key enters through `gateway_secret_env`.

## Tests

No credentials are needed; nothing is created.

```
terraform -chdir=infra/terraform init -backend=false
terraform -chdir=infra/terraform test          # B010.1 and B010.3 to B010.7, with mock providers
uv run infra/terraform/tests/static_checks.py  # B010.2 (no service-account keys) and B010.8 (fmt, validate)
```

| Behaviour | Test |
|---|---|
| B010.1 constitution written only by the operator group, read only by the grader | `tests/b010_1_constitution_access.tftest.hcl` |
| B010.2 no service-account keys | `tests/static_checks.py` (a terraform test cannot enumerate resource types) |
| B010.3 EU regions only | `tests/b010_3_eu_region.tftest.hcl` |
| B010.4 only the gateway holds `roles/aiplatform.user` | `tests/b010_4_aiplatform_user.tftest.hcl` |
| B010.5 internal ingress, no public invoker, image by digest | `tests/b010_5_gateway_ingress.tftest.hcl` |
| B010.6 bucket location, uniform access, public access prevention, versioning | `tests/b010_6_buckets.tftest.hcl` |
| B010.7 budget alerts at 50, 90 and 100% to Pub/Sub | `tests/b010_7_budget_alerts.tftest.hcl` |
| B010.8 fmt and validate | `tests/static_checks.py` |
| B089.1 the Cloud Run gateway off: no images needed, no service, secret or registry, none of their APIs | `tests/b089_1_gateway_off.tftest.hcl` |
| B089.2 the Cloud Run gateway on needs both images pinned by digest | `tests/b089_2_gateway_on_needs_images.tftest.hcl` |
| B089.3 only people impersonate, only the gateway is impersonated, never on the project | `tests/b089_3_impersonators.tftest.hcl` |
| B089.4 the operator group impersonates the gateway's service account and no other | `tests/b089_4_operator_impersonates_gateway.tftest.hcl` |
| B089.5 M2b's services, the budget, the gateway's identity and its credentials command | `tests/b089_5_m2b_apply.tftest.hcl` |

`terraform output -json iam_bindings` lists every binding the environment grants, for review alongside a plan. Changes to the constitution bucket's IAM are constitution changes and go through human review.

## Versions

- Terraform `>= 1.9, < 2.0`; tested with Terraform 1.16.
- `hashicorp/google` and `hashicorp/google-beta` pinned to 8.5.0. That is the newest release at least seven days old: published 29 Sep 2026, while 8.6.0 came out on 6 Oct.
- Lock files hold hashes for linux_amd64, linux_arm64 and darwin_arm64.
- **OpenTofu:** the configuration and tests use only features OpenTofu 1.8 and later support (mock providers, `module` in run blocks, `expect_failures`). This was not run with `tofu`. OpenTofu resolves providers through its own registry, so `tofu init` adds its own lock entries.
