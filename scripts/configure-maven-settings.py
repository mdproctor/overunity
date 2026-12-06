#!/usr/bin/env python3
"""
configure-maven-settings.py — configure Maven settings.xml for overunity builds

Writes elements based on arguments:
  --mirror-url: adds a <mirror> intercepting Central (Google Maven Central)
  --proxy-url: adds a repository + pluginRepository profile (Worker artifact store)

Uses string insertion (not XML parsing) to avoid corrupting namespaces
when setup-java@v4 creates namespaced settings.xml files.

Usage:
  python3 configure-maven-settings.py <settings.xml> [--mirror-url URL] [--proxy-url URL]
"""

import argparse
import re
from pathlib import Path


MIRROR_TEMPLATE = """\
    <mirror>
      <id>{id}</id>
      <mirrorOf>{mirror_of}</mirrorOf>
      <url>{url}</url>
    </mirror>"""

PROFILE_TEMPLATE = """\
    <profile>
      <id>overunity-artifact-store</id>
      <repositories>
        <repository>
          <id>overunity-artifact-store</id>
          <url>{url}</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </repository>
      </repositories>
      <pluginRepositories>
        <pluginRepository>
          <id>overunity-artifact-store-plugins</id>
          <url>{url}</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </pluginRepository>
      </pluginRepositories>
    </profile>"""

ACTIVE_PROFILE = '    <activeProfile>overunity-artifact-store</activeProfile>'


def _insert_into_section(content, section, fragment, settings_tag='</settings>'):
    close_tag = f'</{section}>'
    self_close = re.compile(rf'<{section}\s*/>')
    if close_tag in content:
        return content.replace(close_tag, f'{fragment}\n  {close_tag}', 1)
    if self_close.search(content):
        return self_close.sub(f'<{section}>\n{fragment}\n  </{section}>', content, count=1)
    return content.replace(settings_tag, f'  <{section}>\n{fragment}\n  </{section}>\n{settings_tag}', 1)


def add_mirror(content, mirror_url, mirror_id='overunity-mirror', mirror_of='central'):
    if mirror_id in content:
        return content
    fragment = MIRROR_TEMPLATE.format(url=mirror_url, id=mirror_id, mirror_of=mirror_of)
    return _insert_into_section(content, 'mirrors', fragment)


def add_artifact_store(content, store_url):
    if 'overunity-artifact-store' in content:
        return content
    profile = PROFILE_TEMPLATE.format(url=store_url)
    content = _insert_into_section(content, 'profiles', profile)
    content = _insert_into_section(content, 'activeProfiles', ACTIVE_PROFILE)
    return content


def configure(settings_path, mirror_url=None, mirror_id='overunity-mirror',
              mirror_of='central', proxy_url=None):
    path = Path(settings_path)
    content = path.read_text()
    if mirror_url:
        content = add_mirror(content, mirror_url, mirror_id, mirror_of)
        content = add_mirror(content, mirror_url, 'jboss-redirect', 'jboss-snapshots')
    if proxy_url:
        content = add_artifact_store(content, proxy_url)
    path.write_text(content)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Configure Maven settings.xml')
    parser.add_argument('settings', help='Path to settings.xml')
    parser.add_argument('--mirror-url', default='', help='Maven mirror URL')
    parser.add_argument('--mirror-id', default='overunity-mirror', help='Mirror ID')
    parser.add_argument('--mirror-of', default='central', help='mirrorOf value')
    parser.add_argument('--proxy-url', default='', help='Worker artifact store URL')
    args = parser.parse_args()
    configure(args.settings, args.mirror_url or None, args.mirror_id,
              args.mirror_of, args.proxy_url or None)
