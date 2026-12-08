output "cloudfront_domain_name" {
  description = "CloudFront distribution domain serving the React console."
  value       = module.frontend_cdn.cloudfront_domain_name
}

output "api_alb_dns_name" {
  description = "Public DNS name of the backend Application Load Balancer."
  value       = module.backend_service.alb_dns_name
}

output "ecr_repository_url" {
  description = "ECR repository URL for the LedgerPulse backend container image."
  value       = module.backend_service.ecr_repository_url
}

output "rds_endpoint" {
  description = "RDS PostgreSQL endpoint."
  value       = module.database.db_endpoint
}

output "sqs_queue_url" {
  description = "Primary SQS queue URL for outbox ledger events."
  value       = module.messaging.queue_url
}

output "sqs_dlq_url" {
  description = "Dead letter queue URL for failed event deliveries."
  value       = module.messaging.dlq_url
}
