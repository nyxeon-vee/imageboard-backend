# =============================================================================
# LOCAL ENV: the same claims, applied against LocalStack (fake AWS).
# Run from imageboard-platform/local via `make infra`, or by hand:
#   terraform init && terraform apply
# Requires the kind cluster up (LocalStack reachable at localhost:4566).
# =============================================================================

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}

provider "aws" {
  region     = "us-east-1"
  access_key = "test"                       # LocalStack accepts anything
  secret_key = "test"

  # These four flags mean "don't try to talk to real AWS at all":
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true

  endpoints {
    s3  = "http://localhost:4566"
    sqs = "http://localhost:4566"
  }
}

module "claims" {
  source = "../.."          # <- the SAME main.tf the aws env uses
}

output "queue_url" { value = module.claims.queue_url }
