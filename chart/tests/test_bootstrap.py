"""Chart bootstrap/doctor tests (ADR-0026): fresh-clone init is
dirs-only and idempotent, doctor is read-only and names problems,
manifest byte-identity is the template sync proof.

Run: python3 chart/tests/test_bootstrap.py
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), '..'))
import bootstrap


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, 'tpt_user_files')

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_dirs_only_idempotent(self):
        result = bootstrap.init(self.home)
        chart = os.path.join(self.home, 'chart')
        self.assertEqual(result['chart_dir'], chart)
        # No renders/ dir: standalone HTML is gone (render-removal ADR).
        self.assertFalse(os.path.exists(os.path.join(chart, 'renders')))
        # No user JSON: an empty file would block the Space seed,
        # which applies per file only while absent.
        for name in bootstrap.USER_JSON:
            self.assertFalse(os.path.exists(os.path.join(chart, name)))
        again = bootstrap.init(self.home)
        self.assertEqual(again['created'], [])

    def test_doctor_before_and_after_init(self):
        before = bootstrap.doctor(self.home)
        self.assertFalse(before['ok'])
        self.assertTrue(any('bootstrap.py init' in p
                            for p in before['problems']))
        bootstrap.init(self.home)
        after = bootstrap.doctor(self.home)
        self.assertTrue(after['ok'], after['problems'])
        self.assertEqual(after['tpt_home'], self.home)
        self.assertFalse(any(after['user_files'].values()))

    def test_doctor_names_unparseable_user_file(self):
        bootstrap.init(self.home)
        with open(os.path.join(self.home, 'chart', 'prefs.json'),
                  'w') as f:
            f.write('{not json')
        result = bootstrap.doctor(self.home)
        self.assertFalse(result['ok'])
        self.assertTrue(any('prefs.json' in p
                            for p in result['problems']))

    def test_doctor_refuses_repo_chart_data(self):
        bootstrap.init(self.home)
        fake_repo = os.path.join(self.tmp.name, 'repo')
        os.makedirs(os.path.join(fake_repo, 'chart', 'data'))
        result = bootstrap.doctor(self.home, repo_root=fake_repo)
        self.assertTrue(any('chart/data' in p
                            for p in result['problems']))

    def test_manifest_byte_identity_fingerprint(self):
        # Obsolete item 5: no render() fingerprint; doctor proves
        # template byte-identity from the manifest hashes instead.
        count, problems = bootstrap.manifest_problems()
        self.assertGreater(count, 0)
        self.assertEqual(problems, [])
        bootstrap.init(self.home)
        result = bootstrap.doctor(self.home)
        self.assertTrue(result['ok'], result['problems'])
        self.assertEqual(result['app_template_files'], count)
        self.assertNotIn('render()', result['core_sha256'])
        for rel in bootstrap.CORE_FILES:
            self.assertIn(rel, result['core_sha256'])
        # A tampered template file is named, never silent.
        fake_repo = os.path.join(self.tmp.name, 'repo')
        space = os.path.join(fake_repo, 'chart', 'app', 'space')
        os.makedirs(space)
        with open(os.path.join(space, 'App.tsx'), 'w') as f:
            f.write('tampered')
        manifest = {'files': {'App.tsx': '0' * 64,
                              'gone.ts': '1' * 64}}
        with open(os.path.join(fake_repo, 'chart', 'app',
                               'TEMPLATE.json'), 'w') as f:
            json.dump(manifest, f)
        count, problems = bootstrap.manifest_problems(fake_repo)
        self.assertEqual(count, 2)
        self.assertTrue(any('App.tsx' in p and 'differs' in p
                            for p in problems), problems)
        self.assertTrue(any('gone.ts' in p and 'missing' in p
                            for p in problems), problems)

    def test_main_exit_codes(self):
        self.assertEqual(
            bootstrap.main(['doctor', '--home', self.home]), 1)
        self.assertEqual(
            bootstrap.main(['init', '--home', self.home]), 0)
        self.assertEqual(
            bootstrap.main(['doctor', '--home', self.home, '--json']), 0)
        self.assertEqual(bootstrap.main(['bogus']), 2)


if __name__ == '__main__':
    unittest.main()
