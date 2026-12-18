#!/usr/bin/env bash
# No-op dashboard backend — all operations silently succeed.
# Used when dashboard.backend is 'none' in overunity.yaml.

dashboard_read_progress() { echo '{}'; }
dashboard_write_progress() { :; }
dashboard_read_phase() { echo '{}'; }
dashboard_write_phase() { :; }
dashboard_write_phases() { :; }
dashboard_write_init() { :; }
dashboard_flush() { :; }
