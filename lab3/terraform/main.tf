terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.6"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project = var.project
      Lab     = "3"
    }
  }
}

data "aws_caller_identity" "current" {}

# ---------- Network: private subnets only, no NAT ----------

# Private-only network for the database and the functions that talk to it.
# There is no internet gateway and no NAT: functions reach DynamoDB and S3
# through free gateway VPC endpoints; SQS polling is done by the Lambda service.

data "aws_availability_zones" "available" {
  state = "available"
}

resource "aws_vpc" "main" {
  cidr_block           = "10.30.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = { Name = "${var.project}-vpc" }
}

resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, count.index + 1)
  availability_zone = data.aws_availability_zones.available.names[count.index]
  tags              = { Name = "${var.project}-private-${count.index + 1}" }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "${var.project}-private-rt" }
}

resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

resource "aws_vpc_endpoint" "dynamodb" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.aws_region}.dynamodb"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]
  tags              = { Name = "${var.project}-dynamodb-endpoint" }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]
  tags              = { Name = "${var.project}-s3-endpoint" }
}

resource "aws_security_group" "lambda" {
  name        = "${var.project}-lambda-sg"
  description = "Functions that need the database"
  vpc_id      = aws_vpc.main.id

  egress {
    description = "Any outbound (DB, VPC endpoints)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "db" {
  name        = "${var.project}-db-sg"
  description = "PostgreSQL, reachable only from the functions"
  vpc_id      = aws_vpc.main.id

  ingress {
    description     = "PostgreSQL from Lambda"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.lambda.id]
  }
}

# ---------- RDS PostgreSQL ----------

resource "random_password" "db" {
  length           = 32
  special          = true
  override_special = "-_.~"
}

resource "aws_db_subnet_group" "main" {
  name       = "${var.project}-db-subnets"
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "postgres" {
  identifier              = "${var.project}-db"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = var.db_instance_class
  allocated_storage       = 20
  storage_type            = "gp2"
  db_name                 = "telemetry"
  username                = "lab3admin"
  password                = random_password.db.result
  db_subnet_group_name    = aws_db_subnet_group.main.name
  vpc_security_group_ids  = [aws_security_group.db.id]
  publicly_accessible     = false
  multi_az                = false
  backup_retention_period = 0
  skip_final_snapshot     = true
  deletion_protection     = false
  apply_immediately       = true
}

# ---------- SQS queue + DLQ ----------

resource "aws_sqs_queue" "dlq" {
  name                      = "${var.project}-measurements-dlq"
  message_retention_seconds = 1209600 # 14 days: time for a human to investigate
}

resource "aws_sqs_queue" "measurements" {
  name                      = "${var.project}-measurements"
  message_retention_seconds = 86400
  receive_wait_time_seconds = 20
  # Must be >= 6x the processor timeout (AWS recommendation), otherwise a message
  # can become visible again while it is still being processed.
  visibility_timeout_seconds = 6 * local.processor_timeout

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  queue_url = aws_sqs_queue.dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.measurements.arn]
  })
}

# Someone has to look at the DLQ: the alarm goes off as soon as it is not empty.
resource "aws_cloudwatch_metric_alarm" "dlq_not_empty" {
  alarm_name          = "${var.project}-dlq-not-empty"
  alarm_description   = "Messages failed processing ${var.max_receive_count} times and are waiting in the DLQ"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.dlq.name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
}

# ---------- DynamoDB (raw data) and S3 (camera images) ----------

resource "aws_dynamodb_table" "raw" {
  name         = "${var.project}-raw-measurements"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "sensor_id"
  range_key    = "measured_at"

  attribute {
    name = "sensor_id"
    type = "S"
  }

  attribute {
    name = "measured_at"
    type = "S" # canonical "YYYY-MM-DDTHH:MM:SS.mmmZ": sorts chronologically
  }
}

resource "aws_s3_bucket" "images" {
  bucket        = "${var.project}-images-${data.aws_caller_identity.current.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "images" {
  bucket                  = aws_s3_bucket.images.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "images" {
  bucket = aws_s3_bucket.images.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "images" {
  bucket = aws_s3_bucket.images.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "images" {
  bucket = aws_s3_bucket.images.id
  rule {
    id     = "expire-camera-images"
    status = "Enabled"
    filter {
      prefix = "camera/"
    }
    expiration {
      days = 7
    }
  }
}

# ---------- Lambda functions ----------

# All functions share one deployment package (functions/build/package, made by
# functions/build.sh) and differ by handler, network placement and permissions.

resource "random_password" "api_key" {
  length  = 40
  special = false
}

data "archive_file" "functions" {
  type        = "zip"
  source_dir  = "${path.module}/../functions/build/package"
  output_path = "${path.module}/../functions/build/functions.zip"
}

locals {
  processor_timeout = 15

  db_env = {
    DB_HOST     = aws_db_instance.postgres.address
    DB_PORT     = tostring(aws_db_instance.postgres.port)
    DB_NAME     = aws_db_instance.postgres.db_name
    DB_USER     = aws_db_instance.postgres.username
    DB_PASSWORD = random_password.db.result
  }

  functions = {
    authorizer = {
      handler    = "app.authorizer"
      timeout    = 3
      memory     = 128
      in_vpc     = false
      env        = { API_KEY = random_password.api_key.result }
      statements = []
    }
    ingest = {
      handler = "app.ingest"
      timeout = 5
      memory  = 512 # more memory = more CPU: shorter runs and cold starts, fewer concurrent executions
      in_vpc  = false
      env     = { QUEUE_URL = aws_sqs_queue.measurements.url }
      statements = [{
        actions   = ["sqs:SendMessage"]
        resources = [aws_sqs_queue.measurements.arn]
      }]
    }
    upload-url = {
      handler = "app.upload_url"
      timeout = 5
      memory  = 256
      in_vpc  = false
      env     = { BUCKET_NAME = aws_s3_bucket.images.bucket, UPLOAD_URL_TTL = "300" }
      statements = [{
        actions   = ["s3:PutObject"]
        resources = ["${aws_s3_bucket.images.arn}/camera/*"]
      }]
    }
    processor = {
      handler = "app.process"
      timeout = local.processor_timeout
      memory  = 512
      in_vpc  = true
      env = merge(local.db_env, {
        RAW_TABLE   = aws_dynamodb_table.raw.name
        BUCKET_NAME = aws_s3_bucket.images.bucket
      })
      statements = [
        {
          actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]
          resources = [aws_sqs_queue.measurements.arn]
        },
        {
          actions   = ["dynamodb:PutItem"]
          resources = [aws_dynamodb_table.raw.arn]
        },
        {
          # HeadObject needs s3:GetObject; ListBucket turns a missing key into 404 instead of 403
          actions   = ["s3:GetObject"]
          resources = ["${aws_s3_bucket.images.arn}/camera/*"]
        },
        {
          actions   = ["s3:ListBucket"]
          resources = [aws_s3_bucket.images.arn]
        },
      ]
    }
    history = {
      handler = "app.history"
      timeout = 10
      memory  = 256
      in_vpc  = true
      env = merge(local.db_env, {
        RAW_TABLE        = aws_dynamodb_table.raw.name
        BUCKET_NAME      = aws_s3_bucket.images.bucket
        DOWNLOAD_URL_TTL = "600"
      })
      statements = [
        {
          actions   = ["dynamodb:Query"]
          resources = [aws_dynamodb_table.raw.arn]
        },
        {
          actions   = ["s3:GetObject"]
          resources = ["${aws_s3_bucket.images.arn}/camera/*"]
        },
      ]
    }
  }
}

# --- IAM: one role per function, least privilege ---------------------------

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each           = local.functions
  name               = "${var.project}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "logs" {
  for_each   = { for k, v in local.functions : k => v if !v.in_vpc }
  role       = aws_iam_role.fn[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy_attachment" "vpc" {
  for_each   = { for k, v in local.functions : k => v if v.in_vpc }
  role       = aws_iam_role.fn[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

data "aws_iam_policy_document" "fn" {
  for_each = { for k, v in local.functions : k => v if length(v.statements) > 0 }

  dynamic "statement" {
    for_each = each.value.statements
    content {
      actions   = statement.value.actions
      resources = statement.value.resources
    }
  }
}

resource "aws_iam_role_policy" "fn" {
  for_each = data.aws_iam_policy_document.fn
  name     = "${var.project}-${each.key}"
  role     = aws_iam_role.fn[each.key].id
  policy   = each.value.json
}

# --- Functions ---------------------------------------------------------------

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.project}-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "fn" {
  for_each         = local.functions
  function_name    = "${var.project}-${each.key}"
  role             = aws_iam_role.fn[each.key].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = each.value.handler
  timeout          = each.value.timeout
  memory_size      = each.value.memory
  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  environment {
    variables = each.value.env
  }

  dynamic "vpc_config" {
    for_each = each.value.in_vpc ? [1] : []
    content {
      subnet_ids         = aws_subnet.private[*].id
      security_group_ids = [aws_security_group.lambda.id]
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.fn,
    aws_iam_role_policy_attachment.logs,
    aws_iam_role_policy_attachment.vpc,
    aws_iam_role_policy.fn,
  ]
}

# Queue -> processor. ReportBatchItemFailures: only failed messages are retried.
resource "aws_lambda_event_source_mapping" "processor" {
  event_source_arn                   = aws_sqs_queue.measurements.arn
  function_name                      = aws_lambda_function.fn["processor"].arn
  batch_size                         = var.processor_batch_size
  maximum_batching_window_in_seconds = 1
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.processor_max_concurrency
  }
}

# ---------- API Gateway HTTP API ----------

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.project}-api"
  protocol_type = "HTTP"
  description   = "IoT ingest and history API"
}

resource "aws_cloudwatch_log_group" "api_access" {
  name              = "/aws/apigateway/${var.project}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 300
    throttling_rate_limit  = 200
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api_access.arn
    format = jsonencode({
      requestId      = "$context.requestId"
      routeKey       = "$context.routeKey"
      status         = "$context.status"
      latency        = "$context.responseLatency"
      authorizer     = "$context.authorizer.error"
      integrationErr = "$context.integrationErrorMessage"
    })
  }
}

# --- x-api-key check for every route ---------------------------------------
resource "aws_apigatewayv2_authorizer" "api_key" {
  api_id                            = aws_apigatewayv2_api.http.id
  name                              = "x-api-key"
  authorizer_type                   = "REQUEST"
  authorizer_uri                    = aws_lambda_function.fn["authorizer"].invoke_arn
  authorizer_payload_format_version = "2.0"
  enable_simple_responses           = true
  identity_sources                  = ["$request.header.x-api-key"]
  authorizer_result_ttl_in_seconds  = 300
}

resource "aws_lambda_permission" "authorizer" {
  statement_id  = "AllowApiGatewayAuthorizer"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["authorizer"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/authorizers/${aws_apigatewayv2_authorizer.api_key.id}"
}

# --- Routes -----------------------------------------------------------------
locals {
  routes = {
    "POST /measurements"               = "ingest"
    "POST /uploads"                    = "upload-url"
    "GET /sensors/{sensor_id}/history" = "history"
  }
}

resource "aws_apigatewayv2_integration" "fn" {
  for_each               = toset(values(local.routes))
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.fn[each.key].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 10000
}

resource "aws_apigatewayv2_route" "route" {
  for_each           = local.routes
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = each.key
  target             = "integrations/${aws_apigatewayv2_integration.fn[each.value].id}"
  authorization_type = "CUSTOM"
  authorizer_id      = aws_apigatewayv2_authorizer.api_key.id
}

resource "aws_lambda_permission" "api" {
  for_each      = toset(values(local.routes))
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
