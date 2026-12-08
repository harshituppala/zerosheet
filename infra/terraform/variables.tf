variable "project_name" {
  description = "Base prefix applied to all AWS resources."
  type        = string
  default     = "ledgerpulse"
}

variable "environment" {
  description = "Deployment environment name (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "aws_region" {
  description = "AWS region for LedgerPulse deployment."
  type        = string
  default     = "ca-central-1"
}

variable "vpc_id" {
  description = "Existing VPC identifier hosting ECS services and RDS."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnet identifiers for RDS and ECS tasks."
  type        = list(string)
}

variable "public_subnet_ids" {
  description = "Public subnet identifiers for the Application Load Balancer."
  type        = list(string)
}

variable "db_instance_class" {
  description = "RDS PostgreSQL instance class."
  type        = string
  default     = "db.t4g.medium"
}

variable "db_username" {
  description = "Master database username."
  type        = string
  default     = "ledgerpulse"
}

variable "db_password" {
  description = "Master database password."
  type        = string
  sensitive   = true
}

variable "api_image_tag" {
  description = "Container image tag deployed to ECS API and Worker services."
  type        = string
  default     = "latest"
}

variable "redis_url" {
  description = "ElastiCache or Redis connection URL for real time WebSocket pub/sub."
  type        = string
  default     = "redis://localhost:6379/0"
}
