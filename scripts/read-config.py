#!/usr/bin/env python3
"""
read-config.py — parse overunity.yaml and output shell-sourceable config.

Called by the reactor workflow and composite actions to resolve build
provider, dashboard backend, publish backend, and all config values.

Usage:
  eval "$(python3 scripts/read-config.py)"                    # source into shell
  python3 scripts/read-config.py --json                       # JSON output
  python3 scripts/read-config.py --config path/to/overunity.yaml

Outputs (shell variables):
  OVERUNITY_ORG                 — GitHub org name
  OVERUNITY_BUILD_PROVIDER      — maven | npm | gradle | custom
  OVERUNITY_JAVA_VERSION        — Java version (provider-specific)
  OVERUNITY_NODE_VERSION        — Node version (provider-specific)
  OVERUNITY_BASE_MODULES        — space-separated base module dirs
  OVERUNITY_ARTIFACT_GROUP      — artifact group path for warm cache exclude (e.g. org/kie)
  OVERUNITY_ARTIFACT_SWEEP_PATH — path swept for artifact collection (default: artifact-group;
                                  set broader to capture multi-group projects, e.g. org for
                                  projects with org/kie + org/jbpm + org/drools sub-groups)
  OVERUNITY_PIPELINE            — path to pipeline.yaml
  OVERUNITY_DASHBOARD_BACKEND   — cloudflare | github-pages | none
  OVERUNITY_DASHBOARD_URL       — dashboard worker URL (cloudflare)
  OVERUNITY_DASHBOARD_TOKEN_SECRET — secret name for dashboard auth
  OVERUNITY_PUBLISH_TARGET      — github-pages | r2 | none
  OVERUNITY_PUBLISH_REPO        — target repo (github-pages)
  OVERUNITY_PUBLISH_URL         — target URL (r2)
  OVERUNITY_PUBLISH_TOKEN_SECRET — secret name for publish auth
  OVERUNITY_PUBLISH_REPOS       — space-separated repos to publish
  OVERUNITY_STORAGE_BACKEND     — turso | none
  OVERUNITY_STORAGE_URL         — storage Worker URL
  OVERUNITY_STORAGE_TOKEN_SECRET — secret name for storage auth
  OVERUNITY_COUNTER_BACKEND     — upstash | none
  OVERUNITY_COUNTER_URL         — counter Worker URL
  OVERUNITY_COUNTER_TOKEN_SECRET — secret name for counter auth
  OVERUNITY_PHASE_DEBOUNCE      — debounce seconds for in_progress writes (dashboard)
"""

import argparse
import json
import os
import sys


def load_config(path):
    try:
        import yaml
    except ImportError:
        print('ERROR: PyYAML required. pip install pyyaml', file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(path):
        print(f'ERROR: Config file not found: {path}', file=sys.stderr)
        sys.exit(1)

    with open(path) as f:
        return yaml.safe_load(f) or {}


def resolve_config(raw):
    import re

    build = raw.get('build', {})
    dashboard = raw.get('dashboard', {})
    publish = raw.get('publish', {})
    events = raw.get('events', {})
    storage = raw.get('storage', {})
    counter = raw.get('counter', {})
    health = raw.get('health', {})
    healing = raw.get('healing', {})
    runners = raw.get('runners', {})

    topology_id = raw.get('topology-id', '')
    org = raw.get('org', '')

    if topology_id:
        if not org:
            print('ERROR: topology-id requires org to be set', file=sys.stderr)
            sys.exit(1)
        if not re.match(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$', topology_id):
            print(f'ERROR: topology-id must be a DNS label (lowercase alphanumeric + hyphens, 1-63 chars, no leading/trailing hyphen): {topology_id!r}', file=sys.stderr)
            sys.exit(1)

    dashboard_url = dashboard.get('url', '').rstrip('/')
    if topology_id and dashboard_url:
        dashboard_url = f'{dashboard_url}/t/{topology_id}'

    return {
        'OVERUNITY_ORG': org,
        'OVERUNITY_BUILD_PROVIDER': build.get('provider', 'maven'),
        'OVERUNITY_JAVA_VERSION': str(build.get('java-version', '22')),
        'OVERUNITY_NODE_VERSION': str(build.get('node-version', '22')),
        'OVERUNITY_BASE_MODULES': ' '.join(build.get('base-modules', [])),
        'OVERUNITY_ARTIFACT_GROUP': build.get('artifact-group', ''),
        'OVERUNITY_ARTIFACT_SWEEP_PATH': build.get('artifact-sweep-path', build.get('artifact-group', '')),
        'OVERUNITY_BUILD_FILE': build.get('build-file', ''),
        'OVERUNITY_CACHE_PATH': build.get('cache-path', {'maven': '~/.m2/repository', 'gradle': '~/.gradle/caches', 'npm': 'node_modules', 'rust': '~/.cargo/registry', 'dotnet': '~/.nuget/packages'}.get(build.get('provider', 'maven'), '~/.m2/repository')),
        'OVERUNITY_PIPELINE': raw.get('pipeline', 'pipeline.yaml'),
        'OVERUNITY_DASHBOARD_BACKEND': dashboard.get('backend', 'none'),
        'OVERUNITY_TOPOLOGY_ID': topology_id,
        'OVERUNITY_DASHBOARD_URL': dashboard_url,
        'OVERUNITY_DASHBOARD_REPO': dashboard.get('repo', ''),
        'OVERUNITY_DASHBOARD_TOKEN_SECRET': dashboard.get('token-secret', ''),
        'OVERUNITY_PUBLISH_TARGET': publish.get('target', 'none'),
        'OVERUNITY_PUBLISH_REPO': publish.get('repo', ''),
        'OVERUNITY_PUBLISH_URL': publish.get('url', ''),
        'OVERUNITY_PUBLISH_TOKEN_SECRET': publish.get('token-secret', ''),
        'OVERUNITY_PUBLISH_REPOS': ' '.join(publish.get('repos', [])),
        'OVERUNITY_EXTRA_CACHE_PATH': build.get('extra-cache-path', ''),
        'OVERUNITY_EXTRA_CACHE_KEY': build.get('extra-cache-key', ''),
        'OVERUNITY_EXTRA_WARM_COMMANDS': '|'.join(build.get('extra-warm-commands', [])),
        'OVERUNITY_PRE_BUILD_COMMANDS': '|'.join(build.get('pre-build-commands', [])),
        'OVERUNITY_WARM_MAVEN_POMS': '|'.join(build.get('warm-maven-poms', [])),
        'OVERUNITY_WARM_PLAYWRIGHT': str(build.get('warm-playwright', False)).lower(),
        'OVERUNITY_WARM_BINARIES': json.dumps(build.get('warm-binaries', [])),
        'OVERUNITY_MAVEN_PROXY': build.get('maven-proxy', ''),
        'OVERUNITY_MAVEN_MIRROR': build.get('maven-mirror', 'https://maven-central.storage.googleapis.com/maven2').rstrip('/'),
        'OVERUNITY_BUILD_FLAGS': build.get('flags', ''),
        'OVERUNITY_TEST_FLAGS': build.get('test-flags', ''),
        'OVERUNITY_SKIP_QUALITY_GATES': 'true' if build.get('skip-quality-gates', False) else 'false',
        'OVERUNITY_MAVEN_VERSION': build.get('maven-version', '3.9.12'),
        'OVERUNITY_SNAPSHOT_ARTIFACT': str(build.get('snapshot-artifact', True)).lower(),
        'OVERUNITY_MIRROR_SEED': ' '.join(build.get('mirror-seed', [])),
        'OVERUNITY_MIRROR_PRIME': ' '.join(build.get('mirror-prime', [])),
        'OVERUNITY_EVENTS_BACKEND': events.get('backend', 'none'),
        'OVERUNITY_EVENT_SUBSCRIBERS': json.dumps(events.get('subscribers', [])),
        'OVERUNITY_OTEL_ENDPOINT': events.get('endpoint', ''),
        'OVERUNITY_OTEL_AUTH': events.get('auth', ''),
        'OVERUNITY_OTEL_SERVICE_NAME': events.get('service-name', 'overunity'),
        'OVERUNITY_STORAGE_BACKEND': storage.get('backend', 'none'),
        'OVERUNITY_STORAGE_URL': storage.get('url', ''),
        'OVERUNITY_STORAGE_TOKEN_SECRET': storage.get('token-secret', ''),
        'OVERUNITY_COUNTER_BACKEND': counter.get('backend', 'none'),
        'OVERUNITY_COUNTER_URL': counter.get('url', ''),
        'OVERUNITY_COUNTER_TOKEN_SECRET': counter.get('token-secret', ''),
        'OVERUNITY_SUBMODULE_DEPTH': str(build.get('submodule-depth', 50)),
        'flaky-detection': str(build.get('flaky-detection', False)).lower(),
        'OVERUNITY_PHASE_DEBOUNCE': str(dashboard.get('debounce', '')),
        'OVERUNITY_HEALTH_WINDOW': str(health.get('window', 7)),
        'OVERUNITY_HEALTH_WEIGHTS': json.dumps(health.get('weights', {
            'pass_rate': 0.4, 'heal_effectiveness': 0.25,
            'time_stability': 0.2, 'flaky_rate': 0.15
        })),
        'OVERUNITY_HEALTH_THRESHOLDS': json.dumps(health.get('thresholds', {
            'green': 80, 'yellow': 60
        })),
        'OVERUNITY_HEAL_BUILD_WARNINGS': str(healing.get('build-time-warnings', False)).lower(),
        'OVERUNITY_HEAL_WARN_THRESHOLD': str(healing.get('warn-threshold', 0.7)),
        'OVERUNITY_HEAL_CONSEC_FAILURES': str(healing.get('consecutive-failures', 3)),
        'OVERUNITY_CASCADE': json.dumps(raw.get('cascade', [])),
        'OVERUNITY_PROPAGATION': raw.get('propagation', 'single'),
        'OVERUNITY_CASCADE_SOURCE': raw.get('cascade-source', ''),
        'OVERUNITY_CASCADE_PIPELINE': raw.get('cascade-pipeline', 'docs/pipeline.yaml'),
        'test-timing': build.get('test-timing', 'skip'),
        'OVERUNITY_CACHE_SOURCE': build.get('cache-source', ''),
        'OVERUNITY_CACHE_PROVIDER': runners.get('cache-provider', 'github'),
        'OVERUNITY_RUNNER_SIZE': runners.get('size', 'standard'),
        'OVERUNITY_SELF_HOSTED': str(runners.get('self-hosted', False)).lower(),
        'OVERUNITY_RUNNER_LABELS': ','.join(runners.get('labels', [])),
        'OVERUNITY_RUNS_ON': _resolve_runs_on(runners),
    }


def _resolve_runs_on(runners):
    if runners.get('self-hosted', False):
        labels = runners.get('labels', ['self-hosted', 'linux'])
        return ','.join(labels)
    size = runners.get('size', 'standard')
    size_map = {
        'standard': 'ubuntu-latest',
        'large-4': 'ubuntu-latest-4-cores',
        'large-8': 'ubuntu-latest-8-cores',
        'large-16': 'ubuntu-latest-16-cores',
    }
    return size_map.get(size, 'ubuntu-latest')


def apply_topology(raw, topology_name):
    """Merge a named topology's overrides into raw config before resolving.

    A topology entry can override:
      pipeline:      path to a different pipeline.yaml
      base-modules:  override the global build.base-modules list

    Unknown keys in a topology entry are silently ignored — they may be
    parameters or documentation fields.
    """
    if not topology_name:
        return raw
    topologies = raw.get('topologies', {})
    if topology_name not in topologies:
        print(f'ERROR: topology {topology_name!r} not found in overunity.yaml topologies: '
              f'{list(topologies.keys())}', file=sys.stderr)
        sys.exit(1)
    entry = topologies[topology_name] or {}
    merged = dict(raw)
    if 'pipeline' in entry:
        merged['pipeline'] = entry['pipeline']
    if 'base-modules' in entry:
        merged.setdefault('build', {})
        merged['build'] = dict(merged.get('build', {}))
        merged['build']['base-modules'] = entry['base-modules']
    return merged


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default='overunity.yaml',
                        help='Path to overunity.yaml')
    parser.add_argument('--topology', default='',
                        help='Named topology to use (from overunity.yaml topologies:)')
    parser.add_argument('--json', action='store_true',
                        help='Output as JSON instead of shell variables')
    parser.add_argument('--get', default=None,
                        help='Get a single config value')
    args = parser.parse_args()

    raw = load_config(args.config)
    raw = apply_topology(raw, args.topology)
    config = resolve_config(raw)
    config['OVERUNITY_TOPOLOGY'] = args.topology or ''

    # Read perf-baseline.yaml from the same directory as overunity.yaml (opt-in).
    config_dir = os.path.dirname(os.path.abspath(args.config))
    perf_baseline_path = os.path.join(config_dir, 'perf-baseline.yaml')
    if os.path.exists(perf_baseline_path):
        try:
            import yaml
            with open(perf_baseline_path) as f:
                pb = yaml.safe_load(f) or {}
            # Normalize: each entry can be int or {accepted: int, ...}
            baselines = {}
            for level, entry in pb.items():
                if isinstance(entry, (int, float)):
                    baselines[level] = int(entry)
                elif isinstance(entry, dict):
                    baselines[level] = int(entry.get('accepted', 0))
            config['OVERUNITY_PERF_BASELINES'] = json.dumps(baselines)
        except Exception:
            config['OVERUNITY_PERF_BASELINES'] = '{}'
    else:
        config['OVERUNITY_PERF_BASELINES'] = '{}'

    if args.get:
        key = args.get
        if not key.startswith('OVERUNITY_'):
            key = 'OVERUNITY_' + key.upper()
        print(config.get(key, ''))
        return

    if args.json:
        print(json.dumps(config, indent=2))
        return

    for key, value in sorted(config.items()):
        print(f'{key}={value}')


if __name__ == '__main__':
    main()
