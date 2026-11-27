#!/usr/bin/env bash
# No-op publish backend — all operations silently succeed.
# Used when publish.target is 'none' in overunity.yaml.

publish_upload() { :; }
publish_finalize() { :; }
publish_check() { return 0; }
