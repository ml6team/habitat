# The experiments project: composition only. Logic lives in the modules.
#
# Design note 089: v1 (milestone M2b) applies the services, IAM, storage and the budget. The
# local agentgateway calls the models as the gateway's service account, which the operator
# group may impersonate; agentgateway on Cloud Run (`cloud_gateway`) follows v1.
locals {
  # What the local gateway's model calls, the budget, storage and impersonation need.
  m2b_services = [
    "aiplatform.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudquotas.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "pubsub.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
  ]
  # What only agentgateway on Cloud Run uses (note 010).
  cloud_gateway_services = [
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "modelarmor.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ]
  services = sort(distinct(concat(
    local.m2b_services,
    var.cloud_gateway ? local.cloud_gateway_services : [],
    var.extra_services,
  )))
}

module "project_services" {
  source     = "../../modules/project_services"
  project_id = var.project_id
  services   = local.services
}

module "iam" {
  source     = "../../modules/iam"
  project_id = var.project_id

  # Design note 089: the local agentgateway's credentials impersonate the gateway's identity.
  impersonators = { gateway = [var.operator_group] }

  depends_on = [module.project_services]
}

module "storage" {
  source        = "../../modules/storage"
  project_id    = var.project_id
  location      = var.region
  force_destroy = var.force_destroy
  labels        = var.labels

  writers = {
    runs      = { control = module.iam.service_accounts["control"].member }
    artefacts = { control = module.iam.service_accounts["control"].member }
  }
  readers = {
    runs = {
      grader   = module.iam.service_accounts["grader"].member
      frontend = module.iam.service_accounts["frontend"].member
    }
    artefacts = { grader = module.iam.service_accounts["grader"].member }
  }
  constitution_writers = [var.operator_group]
  constitution_readers = { grader = module.iam.service_accounts["grader"].member }

  depends_on = [module.project_services]
}

module "registry" {
  count      = var.cloud_gateway ? 1 : 0
  source     = "../../modules/registry"
  project_id = var.project_id
  region     = var.region
  labels     = var.labels

  depends_on = [module.project_services]
}

module "budget" {
  source          = "../../modules/budget"
  project_id      = var.project_id
  region          = var.region
  billing_account = var.billing_account
  amount          = var.budget_amount
  labels          = var.labels

  depends_on = [module.project_services]
}

module "gateway" {
  count                 = var.cloud_gateway ? 1 : 0
  source                = "../../modules/gateway"
  project_id            = var.project_id
  region                = var.region
  service_account_email = module.iam.service_accounts["gateway"].email
  image                 = var.gateway_image
  collector_image       = var.collector_image
  deploy                = var.deploy_gateway
  secret_env            = var.gateway_secret_env
  labels                = var.labels

  invokers = {
    control = module.iam.service_accounts["control"].member
    rollout = module.iam.service_accounts["rollout"].member
  }

  depends_on = [module.project_services]
}
