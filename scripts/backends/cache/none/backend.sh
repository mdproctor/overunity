#!/usr/bin/env bash
# No-op cache backend — mirror disabled.

cache_check() { return 0; }
cache_url() { echo ""; }
