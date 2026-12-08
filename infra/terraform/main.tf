locals {
  name_prefix = "${var.project_name}-${var.environment}"
}

module "messaging" {
  source      = "./modules/messaging"
  name_prefix = local.name_prefix
}

module "database" {
  source             = "./modules/database"
  name_prefix        = local.name_prefix
  vpc_id             = var.vpc_id
  private_subnet_ids = var.private_subnet_ids
  instance_class     = var.db_instance_class
  db_username        = var.db_username
  db_password        = var.db_password
  allowed_sg_ids     = [module.backend_service.ecs_security_group_id]
}

module "backend_service" {
  source              = "./modules/backend_service"
  name_prefix         = local.name_prefix
  aws_region          = var.aws_region
  vpc_id              = var.vpc_id
  private_subnet_ids  = var.private_subnet_ids
  public_subnet_ids   = var.public_subnet_ids
  image_tag           = var.api_image_tag
  database_url        = module.database.asyncpg_database_url
  redis_url           = var.redis_url
  sqs_queue_url       = module.messaging.queue_url
  sqs_queue_arn       = module.messaging.queue_arn
  api_log_group_name  = module.observability.api_log_group_name
  work_log_group_name = module.observability.worker_log_group_name
}

module "frontend_cdn" {
  source      = "./modules/frontend_cdn"
  name_prefix = local.name_prefix
  api_domain  = module.backend_service.alb_dns_name
}

module "observability" {
  source           = "./modules/observability"
  name_prefix      = local.name_prefix
  dlq_name         = module.messaging.dlq_name
  db_instance_id   = module.database.db_instance_id
  ecs_cluster_name = "${local.name_prefix}-cluster"
}
