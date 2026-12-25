"""Chart app template tests: manifest integrity, PORTED_FROM gate,
install placeholder substitution, package round-trip.

The template is how a fresh clone recreates the reference Chart
Space wrapper instead of re-deriving it from docs (Dec 20 2026
POC rebuilt the chrome differently). These tests keep the packaged
wrapper honest: hashes match, no deployment path or secret shape
survives, core is not duplicated, and installing then
re-packaging reproduces the template byte for byte.

Run: python3 chart/tests/test_app_template.py
"""

import hashlib
import json
import re
import os
import sys
import tempfile
import unittest

CHART_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(CHART_DIR, 'app'))
import template


class AppTemplateTest(unittest.TestCase):
    def test_check_passes_on_committed_template(self):
        self.assertEqual(template.check(), 0)

    def test_manifest_hashes_are_byte_identity(self):
        # Phase 1 render() migration (class c): after render() goes,
        # template == Space == hosted is proven by these hashes, not
        # by the PORTED_FROM stamp. Pin both while they coexist.
        with open(template.MANIFEST_PATH) as f:
            manifest = json.load(f)
        space = os.path.join(CHART_DIR, 'app', 'space')
        for name, want in manifest['files'].items():
            with open(os.path.join(space, name), 'rb') as f:
                got = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(got, want, name)
        with open(os.path.join(space, 'client/src/App.tsx')) as f:
            stamp = re.search(r'PORTED_FROM: render\(\) sha256 ([0-9a-f]{64})',
                              f.read())
        self.assertIsNotNone(stamp)
        self.assertEqual(stamp.group(1),
                         manifest['ported_from_render_sha256'])

    def test_manifest_covers_wrapper_and_excludes_core(self):
        with open(template.MANIFEST_PATH) as f:
            manifest = json.load(f)
        files = manifest['files']
        for required in (
            'client/src/App.tsx',
            'server/src/actions.ts',
            'server/src/privileged.ts',
            # actions.ts imports it; packaging without it would
            # ship a template that cannot build (Dec 20 2026).
            'server/src/upstream-error.ts',
            'server/src/upstream-error.test.ts',
            'scripts/sync-core.sh',
            'scripts/tpt_setups_rows.py',
        ):
            self.assertIn(required, files)
        self.assertFalse(
            any(name.startswith('server/src/core/') for name in files),
            'core copy is sync-core.sh output, never templated',
        )
        self.assertNotIn('package.json', files)
        self.assertNotIn('space.json', files)

    def test_install_substitutes_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, 'space')
            tpt_dir = os.path.join(tmp, 'tpt')
            tpt_home = os.path.join(tmp, 'tpt_user_files')
            rc = template.install(
                target, tpt_dir, tpt_home, target, 'Chart', 'chart',
                force=False,
            )
            self.assertEqual(rc, 0)
            for relpath in template._template_files():
                with open(os.path.join(target, relpath)) as f:
                    text = f.read()
                for placeholder in template.PLACEHOLDERS:
                    self.assertNotIn(placeholder, text, relpath)
            with open(os.path.join(target, 'server/src/privileged.ts')) as f:
                privileged = f.read()
            self.assertIn('"%s"' % tpt_dir, privileged)
            self.assertIn('"%s"' % tpt_home, privileged)
            with open(os.path.join(target, 'scripts/sync-core.sh')) as f:
                self.assertIn(
                    'CORE="${TPT_CORE_DIR:-%s/chart/core}"' % tpt_dir,
                    f.read(),
                )
            # Scaffold-owned files are never written by install.
            self.assertFalse(os.path.exists(os.path.join(target, 'package.json')))
            self.assertFalse(os.path.exists(os.path.join(target, 'space.json')))

    def test_install_keeps_existing_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, 'space')
            os.makedirs(os.path.join(target, 'client/src'))
            app = os.path.join(target, 'client/src/App.tsx')
            with open(app, 'w') as f:
                f.write('scaffold placeholder\n')
            template.install(
                target, tmp, tmp, target, 'Chart', 'chart', force=False,
            )
            with open(app) as f:
                self.assertEqual(f.read(), 'scaffold placeholder\n')
            template.install(
                target, tmp, tmp, target, 'Chart', 'chart', force=True,
            )
            with open(app) as f:
                self.assertIn('PORTED_FROM', f.read())

    def test_package_round_trip_reproduces_template(self):
        # Install with the reference deployment's path shapes, then
        # package that tree into a scratch template dir: hashes
        # must reproduce the committed manifest exactly.
        with tempfile.TemporaryDirectory() as tmp:
            space = os.path.join(tmp, 'home', 'workspace', 'ts-spaces', 'chart')
            tpt_dir = os.path.join(tmp, 'home', 'workspace', 'tpt')
            tpt_home = os.path.join(tmp, 'home', 'workspace', 'tpt_user_files')
            template.install(
                space, tpt_dir, tpt_home, space, 'Chart', 'chart',
                force=False,
            )
            # package() reads package.json/space.json from the live
            # tree; synthesize them from the installed references.
            for ref, real in (
                ('package.template.json', 'package.json'),
                ('space.template.json', 'space.json'),
            ):
                with open(os.path.join(space, ref)) as f:
                    data = json.load(f)
                with open(os.path.join(space, real), 'w') as f:
                    json.dump(data, f)
            # The live tree's paths are ~/workspace/... shaped; the
            # scrub rules key on that spelling, so point HOME at the
            # scratch home and rewrite installed absolute paths to
            # the tilde spelling the live wrapper carries.
            for relpath in template._template_files():
                path = os.path.join(space, relpath)
                with open(path) as f:
                    text = f.read()
                text = text.replace(space, '~/workspace/ts-spaces/chart')
                text = text.replace(tpt_home, '~/workspace/tpt_user_files')
                text = text.replace(tpt_dir, '~/workspace/tpt')
                text = text.replace(
                    os.path.join(tmp, 'home'), '/home/hatch')
                with open(path, 'w') as f:
                    f.write(text)
            with open(template.MANIFEST_PATH) as f:
                committed = json.load(f)
            scratch_space = os.path.join(tmp, 'template-space')
            scratch_manifest = os.path.join(tmp, 'TEMPLATE.json')
            old_space, old_manifest = (
                template.SPACE_TEMPLATE_DIR, template.MANIFEST_PATH)
            template.SPACE_TEMPLATE_DIR = scratch_space
            template.MANIFEST_PATH = scratch_manifest
            try:
                self.assertEqual(template.package(space), 0)
            finally:
                template.SPACE_TEMPLATE_DIR = old_space
                template.MANIFEST_PATH = old_manifest
            with open(scratch_manifest) as f:
                repackaged = json.load(f)
            self.assertEqual(repackaged['files'], committed['files'])
            self.assertEqual(
                repackaged['ported_from_render_sha256'],
                committed['ported_from_render_sha256'],
            )


if __name__ == '__main__':
    unittest.main()
