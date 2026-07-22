# =============================================================================
# The backend team's INFRASTRUCTURE CLAIMS.
# Not raw resources — calls to the platform team's blueprint modules.
# This file is provider-agnostic; the envs/ folders decide whether it runs
# against LocalStack or real AWS. Same claims, different combinator values.
# =============================================================================

module "images_bucket" {
  source      = "../../imageboard-platform/modules/s3-bucket"
  # ^ relative path works because the repos are sibling folders.
  #   In a real org this would be a git source with a version pin:
  #   source = "git::https://github.com/ORG/imageboard-platform.git//modules/s3-bucket?ref=v1.2.0"
  bucket_name = var.bucket_name
}

module "uploads_queue" {
  source     = "../../imageboard-platform/modules/sqs-queue"
  queue_name = var.queue_name
  # DLQ comes free — the platform module bakes it in.
}

variable "bucket_name" {
  type    = string
  default = "imageboard-images"
}
variable "queue_name" {
  type    = string
  default = "imageboard-uploads"
}

output "queue_url"   { value = module.uploads_queue.queue_url }
output "bucket_name" { value = module.images_bucket.bucket_name }
