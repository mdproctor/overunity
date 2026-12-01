#!/usr/bin/env python3
"""
configure-maven-proxy.py — inject overunity proxy into Maven settings.xml

Adds a server entry for auth and a profile with the proxy as a repository,
activated by default. Releases only — SNAPSHOTs resolve from upstream.

Usage:
  python3 scripts/configure-maven-proxy.py <settings.xml> <proxy-url> <token>
"""

import sys
import xml.etree.ElementTree as ET


def configure(settings_path, proxy_url, token):
    tree = ET.parse(settings_path)
    root = tree.getroot()
    ns = root.tag.replace('settings', '') if '}' in root.tag else ''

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

    tree.write(settings_path, xml_declaration=True)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        print(f'Usage: {sys.argv[0]} <settings.xml> <proxy-url> <token>', file=sys.stderr)
        sys.exit(1)
    configure(sys.argv[1], sys.argv[2], sys.argv[3])
