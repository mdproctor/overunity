#!/usr/bin/env bash
# No-op counter backend — all writes silently succeed, all queries return empty.

counter_record_build() { :; }
counter_record_heal() { :; }
counter_record_tests() { :; }
counter_query_sparkline() { echo '[]'; }
counter_query_rates() { echo '{}'; }
