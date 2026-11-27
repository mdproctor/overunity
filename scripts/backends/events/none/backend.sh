#!/usr/bin/env bash
# No-op events backend — events are silently discarded.
# Used when events.backend is 'none' in overunity.yaml.

events_emit() { :; }
events_query() { echo '[]'; }
