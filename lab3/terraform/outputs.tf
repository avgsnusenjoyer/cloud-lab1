output "api_base_url" {
  description = "Public URL of the ingest / history API"
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "api_key" {
  description = "Value for the x-api-key header (terraform output -raw api_key)"
  value       = random_password.api_key.result
  sensitive   = true
}

output "queue_url" {
  value = aws_sqs_queue.measurements.url
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.url
}

output "raw_table" {
  value = aws_dynamodb_table.raw.name
}

output "images_bucket" {
  value = aws_s3_bucket.images.bucket
}

output "db_endpoint" {
  value = aws_db_instance.postgres.address
}

output "function_names" {
  value = { for k, f in aws_lambda_function.fn : k => f.function_name }
}
