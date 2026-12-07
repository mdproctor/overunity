#!/usr/bin/env bash
# No-op storage backend — all writes silently succeed, all queries return empty.
# Used when storage.backend is 'none' in overunity.yaml.

storage_flush() { :; }
storage_query_builds() { echo '[]'; }
storage_query_flaky_tests() { echo '[]'; }
storage_query_heal_stats() { echo '[]'; }
storage_query_health_score() { echo '{"score":null,"build_count":0,"daily":[]}'; }
storage_query_dora_metrics() { echo '{"current":null,"previous":null,"daily":[]}'; }
