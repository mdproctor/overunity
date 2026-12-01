#!/usr/bin/env python3
"""Tests for check-cycles.py POM scanning."""
import sys
import tempfile
import textwrap
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
from importlib import import_module
cc = import_module('check-cycles')


MINIMAL_POM = textwrap.dedent("""\
    <?xml version="1.0"?>
    <project xmlns="http://maven.apache.org/POM/4.0.0">
        <groupId>io.casehub</groupId>
        <artifactId>test-module</artifactId>
    </project>
""")


class TestIsModulePom(unittest.TestCase):

    def _make_pom(self, tmp: Path, *parts: str) -> Path:
        d = tmp
        for p in parts:
            d = d / p
        d.mkdir(parents=True, exist_ok=True)
        pom = d / 'pom.xml'
        pom.write_text(MINIMAL_POM)
        return pom

    def test_root_pom_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = repo / 'pom.xml'
            pom.write_text(MINIMAL_POM)
            self.assertTrue(cc._is_module_pom(pom, repo))

    def test_declared_module_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, 'core')
            self.assertTrue(cc._is_module_pom(pom, repo, {'core'}))

    def test_undeclared_module_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, 'stray')
            self.assertFalse(cc._is_module_pom(pom, repo, {'core'}))

    def test_skip_idea(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, '.idea', 'modules')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_skip_vscode(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, '.vscode', 'cache')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_skip_gradle(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, '.gradle', 'caches')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_skip_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, '.settings')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_skip_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, 'out', 'production')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_skip_dot_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pom = self._make_pom(repo, '.project')
            self.assertFalse(cc._is_module_pom(pom, repo))

    def test_existing_skips_still_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for skip in ['target', '.git', '.claude', 'node_modules',
                         '.mvn', 'src', '.overunity']:
                pom = self._make_pom(repo, skip, 'sub')
                self.assertFalse(cc._is_module_pom(pom, repo),
                                 f'{skip} should be skipped')


def _write_pom(path: Path, group_id: str, artifact_id: str,
               parent_group: str | None = None, deps: list | None = None):
    parts = ['<?xml version="1.0"?>',
             '<project xmlns="http://maven.apache.org/POM/4.0.0">']
    if parent_group:
        parts.append(f'  <parent><groupId>{parent_group}</groupId>'
                     f'<artifactId>parent</artifactId><version>1</version></parent>')
    if group_id:
        parts.append(f'  <groupId>{group_id}</groupId>')
    parts.append(f'  <artifactId>{artifact_id}</artifactId>')
    if deps:
        parts.append('  <dependencies>')
        for g, a in deps:
            parts.append(f'    <dependency><groupId>{g}</groupId>'
                         f'<artifactId>{a}</artifactId></dependency>')
        parts.append('  </dependencies>')
    parts.append('</project>')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(parts))


class TestScanArtifactsGroupId(unittest.TestCase):

    def test_matching_group_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'pom.xml').write_text(textwrap.dedent("""\
                <?xml version="1.0"?>
                <project xmlns="http://maven.apache.org/POM/4.0.0">
                    <groupId>io.casehub</groupId>
                    <artifactId>parent</artifactId>
                    <modules><module>core</module></modules>
                </project>
            """))
            _write_pom(repo / 'core' / 'pom.xml', 'io.casehub', 'core-mod')
            arts = cc.scan_artifacts(repo, 'io.casehub')
            self.assertIn('core-mod', arts)
            self.assertIn('parent', arts)

    def test_different_group_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'pom.xml').write_text(textwrap.dedent("""\
                <?xml version="1.0"?>
                <project xmlns="http://maven.apache.org/POM/4.0.0">
                    <groupId>io.casehub</groupId>
                    <artifactId>parent</artifactId>
                    <modules><module>vendor</module></modules>
                </project>
            """))
            _write_pom(repo / 'vendor' / 'pom.xml', 'com.other', 'vendor-lib')
            arts = cc.scan_artifacts(repo, 'io.casehub')
            self.assertNotIn('vendor-lib', arts)

    def test_inherited_group_from_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'pom.xml').write_text(textwrap.dedent("""\
                <?xml version="1.0"?>
                <project xmlns="http://maven.apache.org/POM/4.0.0">
                    <groupId>io.casehub</groupId>
                    <artifactId>parent</artifactId>
                    <modules><module>core</module></modules>
                </project>
            """))
            _write_pom(repo / 'core' / 'pom.xml', '',
                       'inherited-mod', parent_group='io.casehub')
            arts = cc.scan_artifacts(repo, 'io.casehub')
            self.assertIn('inherited-mod', arts)

    def test_no_group_at_all_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'pom.xml').write_text(textwrap.dedent("""\
                <?xml version="1.0"?>
                <project xmlns="http://maven.apache.org/POM/4.0.0">
                    <artifactId>orphan</artifactId>
                </project>
            """))
            arts = cc.scan_artifacts(repo, 'io.casehub')
            self.assertNotIn('orphan', arts)


class TestCollisionDetection(unittest.TestCase):

    def _setup_repos(self, tmp_path: Path,
                     repos: dict[str, list[tuple[str, str]]]) -> dict[str, Path]:
        result = {}
        for name, artifacts in repos.items():
            repo = tmp_path / name
            modules = []
            for i, (aid, gid) in enumerate(artifacts):
                mod_dir = f'mod{i}'
                modules.append(mod_dir)
                _write_pom(repo / mod_dir / 'pom.xml', gid, aid)
            mod_xml = ''.join(f'<module>{m}</module>' for m in modules)
            (repo / 'pom.xml').write_text(
                f'<?xml version="1.0"?>'
                f'<project xmlns="http://maven.apache.org/POM/4.0.0">'
                f'<groupId>io.casehub</groupId>'
                f'<artifactId>{name}-parent</artifactId>'
                f'<modules>{mod_xml}</modules>'
                f'</project>')
            result[name] = repo
        return result

    def test_no_collision_different_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            repos = self._setup_repos(Path(tmp), {
                'alpha': [('alpha-core', 'io.casehub')],
                'beta': [('beta-core', 'io.casehub')],
            })
            art_to_repo, collisions = cc.build_artifact_map(repos, 'io.casehub')
            self.assertEqual(art_to_repo.get('alpha-core'), 'alpha')
            self.assertEqual(art_to_repo.get('beta-core'), 'beta')
            self.assertEqual(len(collisions), 0)

    def test_collision_same_artifact_same_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            repos = self._setup_repos(Path(tmp), {
                'alpha': [('shared-api', 'io.casehub')],
                'beta': [('shared-api', 'io.casehub')],
            })
            art_to_repo, collisions = cc.build_artifact_map(repos, 'io.casehub')
            self.assertNotIn('shared-api', art_to_repo)
            self.assertIn('shared-api', collisions)

    def test_no_collision_different_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            repos = self._setup_repos(Path(tmp), {
                'alpha': [('platform-api', 'io.casehub')],
                'beta': [('platform-api', 'com.other')],
            })
            art_to_repo, collisions = cc.build_artifact_map(repos, 'io.casehub')
            self.assertEqual(art_to_repo.get('platform-api'), 'alpha')
            self.assertEqual(len(collisions), 0)

    def test_three_way_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            repos = self._setup_repos(Path(tmp), {
                'alpha': [('shared-api', 'io.casehub')],
                'beta': [('shared-api', 'io.casehub')],
                'gamma': [('shared-api', 'io.casehub')],
            })
            art_to_repo, collisions = cc.build_artifact_map(repos, 'io.casehub')
            self.assertNotIn('shared-api', art_to_repo)
            self.assertIn('shared-api', collisions)


if __name__ == '__main__':
    unittest.main()
