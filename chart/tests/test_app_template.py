"""Chart app template tests: manifest byte-identity,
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
        # render() removal (Dec 25 2026): template == Space ==
        # hosted is proven by these manifest hashes, not by a
        # PORTED_FROM stamp (obsolete item 5, deleted with it).
        with open(template.MANIFEST_PATH) as f:
            manifest = json.load(f)
        self.assertNotIn('ported_from_render_sha256', manifest)
        space = os.path.join(CHART_DIR, 'app', 'space')
        for name, want in manifest['files'].items():
            with open(os.path.join(space, name), 'rb') as f:
                got = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(got, want, name)
        with open(os.path.join(space, 'client/src/App.tsx')) as f:
            self.assertNotIn('PORTED_FROM', f.read())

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
                self.assertIn('the one UI source', f.read())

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
            self.assertNotIn('ported_from_render_sha256', repackaged)


    # -- Item 1.2: check_live tests --

    def _make_installed_space(self, tmp):
        """Install template into a scratch Space, rewrite paths to tilde form,
        and synthesize package.json/space.json. Returns the space dir."""
        space = os.path.join(tmp, 'home', 'workspace', 'ts-spaces', 'chart')
        tpt_dir = os.path.join(tmp, 'home', 'workspace', 'tpt')
        tpt_home = os.path.join(tmp, 'home', 'workspace', 'tpt_user_files')
        template.install(
            space, tpt_dir, tpt_home, space, 'Chart', 'chart', force=False,
        )
        for ref, real in (
            ('package.template.json', 'package.json'),
            ('space.template.json', 'space.json'),
        ):
            with open(os.path.join(space, ref)) as f:
                data = json.load(f)
            with open(os.path.join(space, real), 'w') as f:
                json.dump(data, f)
        for relpath in template._template_files():
            path = os.path.join(space, relpath)
            with open(path) as f:
                text = f.read()
            text = text.replace(space, '~/workspace/ts-spaces/chart')
            text = text.replace(tpt_home, '~/workspace/tpt_user_files')
            text = text.replace(tpt_dir, '~/workspace/tpt')
            text = text.replace(os.path.join(tmp, 'home'), '/home/hatch')
            with open(path, 'w') as f:
                f.write(text)
        return space

    def test_check_live_clean_on_installed_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            space = self._make_installed_space(tmp)
            self.assertEqual(template.check_live(space), 0)

    def test_check_live_names_modified_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            space = self._make_installed_space(tmp)
            app = os.path.join(space, 'client/src/App.tsx')
            with open(app, 'a') as f:
                f.write('// extra line\n')
            rc = template.check_live(space)
            self.assertEqual(rc, 1)
            # Captured stdout should name App.tsx.
            import io
            import contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                template.check_live(space)
            self.assertIn('App.tsx', buf.getvalue())

    def test_check_live_extra_file_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            space = self._make_installed_space(tmp)
            extra = os.path.join(space, 'client/src/sneaky.ts')
            with open(extra, 'w') as f:
                f.write('export {};\n')
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = template.check_live(space)
            self.assertEqual(rc, 1)
            self.assertIn('sneaky.ts', buf.getvalue())

    def test_check_live_folder_in_allowlisted_dir_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            space = self._make_installed_space(tmp)
            os.makedirs(os.path.join(space, 'client/src/subdir'))
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = template.check_live(space)
            self.assertEqual(rc, 1)
            self.assertIn('subdir', buf.getvalue())
            self.assertIn('directory', buf.getvalue())

    # -- Item 1.4: package refuses folders --

    def test_package_refuses_folder_in_allowlisted_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            space = os.path.join(tmp, 'home', 'workspace', 'ts-spaces', 'chart')
            tpt_dir = os.path.join(tmp, 'home', 'workspace', 'tpt')
            tpt_home = os.path.join(tmp, 'home', 'workspace', 'tpt_user_files')
            template.install(
                space, tpt_dir, tpt_home, space, 'Chart', 'chart', force=False,
            )
            os.makedirs(os.path.join(space, 'client/src/components'))
            scratch_space = os.path.join(tmp, 'template-out')
            scratch_manifest = os.path.join(tmp, 'TEMPLATE-out.json')
            old_space = template.SPACE_TEMPLATE_DIR
            old_manifest = template.MANIFEST_PATH
            template.SPACE_TEMPLATE_DIR = scratch_space
            template.MANIFEST_PATH = scratch_manifest
            try:
                rc = template.package(space)
            finally:
                template.SPACE_TEMPLATE_DIR = old_space
                template.MANIFEST_PATH = old_manifest
            self.assertEqual(rc, 1)
            self.assertFalse(os.path.isdir(scratch_space),
                             'template tree must not be written on folder refusal')

    # -- Item 1.3: sync-core.sh tests --

    def test_sync_core_manifest_and_hand_edit_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            core_dir = os.path.join(tmp, 'core')
            space_dir = os.path.join(tmp, 'space')
            scripts_dir = os.path.join(space_dir, 'scripts')
            dest_dir = os.path.join(space_dir, 'server', 'src', 'core')
            os.makedirs(core_dir)
            os.makedirs(os.path.join(core_dir, 'vendor'))
            os.makedirs(scripts_dir)
            os.makedirs(dest_dir, exist_ok=True)
            # Create the 4 core files.
            for name in ('analysis_chart.py', 'theme.json', 'chart_store.py'):
                with open(os.path.join(core_dir, name), 'w') as f:
                    f.write('core content of %s\n' % name)
            vendor_dir = os.path.join(core_dir, 'vendor')
            with open(os.path.join(vendor_dir,
                      'lightweight-charts-4.2.0.standalone.js'), 'w') as f:
                f.write('// vendor lib\n')
            # Copy the template sync-core.sh, replace {{TPT_DIR}} placeholder.
            src_script = os.path.join(
                CHART_DIR, 'app', 'space', 'scripts', 'sync-core.sh')
            with open(src_script) as f:
                script = f.read()
            script = script.replace('{{TPT_DIR}}', tmp)
            with open(os.path.join(scripts_dir, 'sync-core.sh'), 'w') as f:
                f.write(script)
            os.chmod(os.path.join(scripts_dir, 'sync-core.sh'), 0o755)
            env = dict(os.environ, TPT_CORE_DIR=core_dir)
            import subprocess
            # First sync: should succeed and create manifest.
            r = subprocess.run(
                ['bash', os.path.join(scripts_dir, 'sync-core.sh')],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            manifest = os.path.join(dest_dir, '.core-sync-manifest')
            self.assertTrue(os.path.exists(manifest))
            # Plant .orig file, run again: .orig should be cleaned.
            orig_file = os.path.join(dest_dir, 'analysis_chart.py.orig')
            with open(orig_file, 'w') as f:
                f.write('leftover\n')
            r = subprocess.run(
                ['bash', os.path.join(scripts_dir, 'sync-core.sh')],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(os.path.exists(orig_file))
            self.assertIn('cleaned', r.stdout)
            # Hand-edit a synced file: next sync should fail.
            edited = os.path.join(dest_dir, 'analysis_chart.py')
            with open(edited, 'w') as f:
                f.write('hand-edited content\n')
            r = subprocess.run(
                ['bash', os.path.join(scripts_dir, 'sync-core.sh')],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('hand-edited', r.stderr)
            # Dest file must still be the hand-edited content.
            with open(edited) as f:
                self.assertEqual(f.read(), 'hand-edited content\n')
            # --force overrides: sync succeeds and restores byte-identical.
            r = subprocess.run(
                ['bash', os.path.join(scripts_dir, 'sync-core.sh'), '--force'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(edited) as f:
                self.assertEqual(f.read(), 'core content of analysis_chart.py\n')


if __name__ == '__main__':
    unittest.main()
