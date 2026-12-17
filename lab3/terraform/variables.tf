variable "aws_region" {
  type    = string
  default = "eu-north-1"
}

variable "project" {
  description = "Prefix for all resource names"
  type        = string
  default     = "cloud-lab3"
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "processor_max_concurrency" {
  description = "Max concurrent processor invocations (bounds DB connections). SQS minimum is 2."
  type        = number
  default     = 2
}

variable "processor_batch_size" {
  type    = number
  default = 10
}

variable "max_receive_count" {
  description = "Processing attempts before a message is moved to the dead-letter queue"
  type        = number
  default     = 3
}

variable "log_retention_days" {
  type    = number
  default = 7
}
