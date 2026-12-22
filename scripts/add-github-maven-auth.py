#!/usr/bin/env python3
"""Add GitHub Packages server authentication to Maven settings.xml.

Many projects publish Maven dependencies to GitHub Packages (pkg.github.com)
which requires a token even for public packages in some GitHub orgs.
This script adds a <server id="github"> entry with the provided credentials.

Usage: python3 add-github-maven-auth.py <settings.xml> <actor> <token>
"""

import sys
from xml.etree import ElementTree as ET

settings_path, actor, token = sys.argv[1], sys.argv[2], sys.argv[3]

ET.register_namespace('', '')
try:
    tree = ET.parse(settings_path)
    root = tree.getroot()
except Exception:
    root = ET.Element('settings')
    tree = ET.ElementTree(root)

servers = root.find('servers')
if servers is None:
    servers = ET.SubElement(root, 'servers')

# Check if github server already exists
existing = [s for s in servers.findall('server') if s.findtext('id') == 'github']
if not existing:
    server = ET.SubElement(servers, 'server')
    ET.SubElement(server, 'id').text = 'github'
    ET.SubElement(server, 'username').text = actor
    ET.SubElement(server, 'password').text = token

tree.write(settings_path, xml_declaration=True, encoding='UTF-8')
print(f'Maven: github server auth added for GitHub Packages (actor={actor})')
