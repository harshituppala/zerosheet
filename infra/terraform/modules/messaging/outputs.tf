output "queue_url" {
  value = aws_sqs_queue.events.url
}

output "queue_arn" {
  value = aws_sqs_queue.events.arn
}

output "dlq_url" {
  value = aws_sqs_queue.events_dlq.url
}

output "dlq_name" {
  value = aws_sqs_queue.events_dlq.name
}
