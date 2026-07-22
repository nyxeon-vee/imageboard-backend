# =============================================================================
# REAL AWS ENV: identical claims, real provider. This is the entire diff
# between fake and real — the provider block. That's the payoff of the
# module/env split.
# COST: S3 + SQS at this scale are effectively free (pennies). The expensive
# part is the EKS cluster in imageboard-platform/cluster/aws — destroy that.
# =============================================================================

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}

provider "aws" {
  region = "us-east-1"
  # Credentials come from your environment (aws configure / SSO), never files.
}

module "claims" {
  source = "../.."
  # S3 names are GLOBAL across all of AWS — pick something unique:
  bucket_name = "imageboard-images-CHANGE-ME-something-unique"
}

output "queue_url" { value = module.claims.queue_url }
