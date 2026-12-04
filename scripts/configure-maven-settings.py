#!/usr/bin/env python3
"""
configure-maven-settings.py — configure Maven settings.xml for overunity builds

Writes elements based on arguments:
  --mirror-url: adds a <mirror> intercepting Central (Google Maven Central)
  --proxy-url: adds a repository + pluginRepository profile (Worker artifact store)

Usage:
  python3 configure-maven-settings.py <settings.xml> [--mirror-url URL] [--proxy-url URL]
"""

import argparse
import sys
import xml.etree.ElementTree as ET


def add_mirror(root, ns, mirror_url):
    mirrors = root.find(f'{ns}mirrors')
    if mirrors is None:
        mirrors = ET.SubElement(root, 'mirrors')
    mirror = ET.SubElement(mirrors, 'mirror')
    ET.SubElement(mirror, 'id').text = 'overunity-mirror'
    ET.SubElement(mirror, 'mirrorOf').text = 'central'
    ET.SubElement(mirror, 'url').text = mirror_url


def add_artifact_store(root, ns, store_url):
    profiles = root.find(f'{ns}profiles')
    if profiles is None:
        profiles = ET.SubElement(root, 'profiles')
    profile = ET.SubElement(profiles, 'profile')
    ET.SubElement(profile, 'id').text = 'overunity-artifact-store'

    repos = ET.SubElement(profile, 'repositories')
    repo = ET.SubElement(repos, 'repository')
    ET.SubElement(repo, 'id').text = 'overunity-artifact-store'
    ET.SubElement(repo, 'url').text = store_url
    releases = ET.SubElement(repo, 'releases')
    ET.SubElement(releases, 'enabled').text = 'true'
    snapshots = ET.SubElement(repo, 'snapshots')
    ET.SubElement(snapshots, 'enabled').text = 'false'

    plugin_repos = ET.SubElement(profile, 'pluginRepositories')
    plugin_repo = ET.SubElement(plugin_repos, 'pluginRepository')
    ET.SubElement(plugin_repo, 'id').text = 'overunity-artifact-store-plugins'
    ET.SubElement(plugin_repo, 'url').text = store_url
    plugin_releases = ET.SubElement(plugin_repo, 'releases')
    ET.SubElement(plugin_releases, 'enabled').text = 'true'
    plugin_snapshots = ET.SubElement(plugin_repo, 'snapshots')
    ET.SubElement(plugin_snapshots, 'enabled').text = 'false'

    active = root.find(f'{ns}activeProfiles')
    if active is None:
        active = ET.SubElement(root, 'activeProfiles')
    ET.SubElement(active, 'activeProfile').text = 'overunity-artifact-store'


def configure(settings_path, mirror_url=None, proxy_url=None):
    tree = ET.parse(settings_path)
    root = tree.getroot()
    ns = root.tag.replace('settings', '') if '}' in root.tag else ''

    if mirror_url:
        add_mirror(root, ns, mirror_url)
    if proxy_url:
        add_artifact_store(root, ns, proxy_url)

    tree.write(settings_path, xml_declaration=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Configure Maven settings.xml')
    parser.add_argument('settings', help='Path to settings.xml')
    parser.add_argument('--mirror-url', default='', help='Maven mirror URL (Google Maven Central)')
    parser.add_argument('--proxy-url', default='', help='Worker artifact store URL')
    args = parser.parse_args()
    configure(args.settings, args.mirror_url or None, args.proxy_url or None)
