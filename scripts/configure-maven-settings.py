#!/usr/bin/env python3
"""
configure-maven-settings.py — configure Maven settings.xml for overunity builds

Writes two independent elements based on arguments:
  --mirror-url: adds a <mirror> element intercepting Central (catches plugin resolution)
  --proxy-url + --proxy-token: adds a repository profile (for org proxies)

Usage:
  python3 configure-maven-settings.py <settings.xml> [--mirror-url URL] [--proxy-url URL --proxy-token TOKEN]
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


def add_proxy(root, ns, proxy_url, token):
    servers = root.find(f'{ns}servers')
    if servers is None:
        servers = ET.SubElement(root, 'servers')
    server = ET.SubElement(servers, 'server')
    ET.SubElement(server, 'id').text = 'overunity-proxy'
    ET.SubElement(server, 'username').text = 'proxy'
    ET.SubElement(server, 'password').text = token

    profiles = root.find(f'{ns}profiles')
    if profiles is None:
        profiles = ET.SubElement(root, 'profiles')
    profile = ET.SubElement(profiles, 'profile')
    ET.SubElement(profile, 'id').text = 'overunity-proxy'
    repos = ET.SubElement(profile, 'repositories')
    repo = ET.SubElement(repos, 'repository')
    ET.SubElement(repo, 'id').text = 'overunity-proxy'
    ET.SubElement(repo, 'url').text = proxy_url
    releases = ET.SubElement(repo, 'releases')
    ET.SubElement(releases, 'enabled').text = 'true'
    snapshots = ET.SubElement(repo, 'snapshots')
    ET.SubElement(snapshots, 'enabled').text = 'false'

    active = root.find(f'{ns}activeProfiles')
    if active is None:
        active = ET.SubElement(root, 'activeProfiles')
    ET.SubElement(active, 'activeProfile').text = 'overunity-proxy'


def configure(settings_path, mirror_url=None, proxy_url=None, proxy_token=None):
    tree = ET.parse(settings_path)
    root = tree.getroot()
    ns = root.tag.replace('settings', '') if '}' in root.tag else ''

    if mirror_url:
        add_mirror(root, ns, mirror_url)
    if proxy_url and proxy_token:
        add_proxy(root, ns, proxy_url, proxy_token)

    tree.write(settings_path, xml_declaration=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Configure Maven settings.xml')
    parser.add_argument('settings', help='Path to settings.xml')
    parser.add_argument('--mirror-url', default='', help='Maven mirror URL')
    parser.add_argument('--proxy-url', default='', help='Maven proxy URL')
    parser.add_argument('--proxy-token', default='', help='Maven proxy auth token')
    args = parser.parse_args()
    configure(args.settings, args.mirror_url or None, args.proxy_url or None, args.proxy_token or None)
