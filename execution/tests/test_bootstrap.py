"""Whole-system bootstrap tests (ADR-0027): init is dirs-only and
idempotent, doctor aggregates read-only and names problems and
warnings, ai-brief is a complete setup brief with no secret values.

Run: python3 execution/tests/test_bootstrap.py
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
        self.ssh_config = os.path.join(self.tmp.name, 'ssh_config')

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_dirs_only_idempotent(self):
        result = bootstrap.init(self.home)
        self.assertTrue(result['ok'], result['problems'])
        for path in bootstrap.layout_dirs(self.home):
            self.assertTrue(os.path.isdir(path), path)
        # Dirs only: no setup/config/chart JSON anywhere, so absent
        # config stays valid and a Space seed is never blocked.
        for root, _dirs, files in os.walk(self.home):
            self.assertEqual(files, [], root)
        again = bootstrap.init(self.home)
        self.assertTrue(again['ok'])
        self.assertEqual(again['created'], [])

    def test_init_refuses_home_inside_repo(self):
        inside = os.path.join(bootstrap.ROOT, 'tpt_user_files')
        result = bootstrap.init(inside)
        self.assertFalse(result['ok'])
        self.assertEqual(result['created'], [])
        self.assertFalse(os.path.exists(inside))
        self.assertTrue(any('inside the repo' in p
                            for p in result['problems']))

    def test_doctor_before_and_after_init(self):
        code, before = bootstrap.doctor(
            home=self.home, env={}, ssh_config=self.ssh_config)
        self.assertEqual(code, 1)
        self.assertTrue(before['problems'])
        bootstrap.init(self.home)
        code, after = bootstrap.doctor(
            home=self.home, env={}, ssh_config=self.ssh_config)
        self.assertEqual(code, 0, after['problems'])
        self.assertTrue(after['ok'])
        self.assertEqual(after['tpt_home'], self.home)
        self.assertEqual(after['setups']['bitunix']['active'], 0)
        self.assertNotIn('render()', after['chart_core_sha256'])
        self.assertIn('analysis_chart.py', after['chart_core_sha256'])
        # Warnings name the unconfigured optional pieces.
        joined = '\n'.join(after['warnings'])
        self.assertIn('TPT_HOME env is unset', joined)
        self.assertIn('separate', joined)
        self.assertIn('shadow', joined)
        self.assertIn('TPT_TELEGRAM_BOT_TOKEN', joined)
        self.assertIn('signer-host alias', joined)

    def test_doctor_home_inside_repo_is_problem(self):
        inside = os.path.join(bootstrap.ROOT, 'tpt_user_files')
        code, report = bootstrap.doctor(
            home=inside, env={}, ssh_config=self.ssh_config)
        self.assertEqual(code, 1)
        self.assertTrue(any('inside the repo' in p
                            for p in report['problems']))

    def test_no_secret_values_in_doctor_or_brief(self):
        bootstrap.init(self.home)
        env = {
            'TPT_HOME': self.home,
            'TPT_CHANNELS': 'discord,telegram',
            'TPT_DISCORD_WEBHOOK_URL': 'https://example.invalid/SECRET1',
            'TPT_TELEGRAM_BOT_TOKEN': 'SECRET2',
            'TPT_TELEGRAM_CHAT_ID': 'SECRET3',
        }
        _code, report = bootstrap.doctor(
            home=self.home, env=env, ssh_config=self.ssh_config)
        brief = bootstrap.ai_brief(
            home=self.home, env=env, ssh_config=self.ssh_config)
        for secret in ('SECRET1', 'SECRET2', 'SECRET3',
                       'example.invalid'):
            self.assertNotIn(secret, json.dumps(report))
            self.assertNotIn(secret, brief)

    def test_ai_brief_covers_setup_end_to_end(self):
        bootstrap.init(self.home)
        brief = bootstrap.ai_brief(
            home=self.home, env={'TPT_HOME': self.home},
            ssh_config=self.ssh_config)
        for needle in (
                self.home,
                'execution/bootstrap.py init',
                'execution/bootstrap.py doctor',
                'TPT_HOME',
                'hashes are the sync proof',
                'no standalone',
                'Mirror bridge caveats',
                'hash-guarded mirror',
                'separate host/container with',
                'its own filesystem and DB',
                'Same\nabsolute paths are shadow copies',
                'Symlinks resolve inside the',
                'never reach VM user files',
                'export/import explicitly',
                'hashes and conflict handling',
                'shared mount or hosted',
                'does not share files',
                'core first',
                'trading-monitor',
                'monitor-runbook.md',
                'create_setup.py',
                'no daily loss limit',
                'names only',
                'stdlib only',
                'Bootstrap creates no schedules',
        ):
            self.assertIn(needle, brief)

    def test_space_platform_fact_pinned_in_docs(self):
        # Verified Dec 20, 2026: a Space is not the agent VM, so no
        # doc may imply a shared mount, shared path, or symlink
        # bridge to VM user files.
        root = bootstrap.ROOT
        docs = {}
        for rel in ('BOOTSTRAP.md', 'chart/README.md',
                    'chart/docs/adr/chart-hosting.md',
                    'docs/adr/0026-chart-core-in-repo.md',
                    'docs/adr/0027-bootstrap-ai-brief.md'):
            with open(os.path.join(root, rel)) as f:
                docs[rel] = ' '.join(f.read().split())
        for rel, text in docs.items():
            for needle in (
                    'separate host/container',
                    'its own filesystem and DB',
                    'shadow copies',
                    'Symlinks resolve inside the Space host',
                    'never reach VM user files',
                    'export/import explicitly',
                    'hashes and conflict handling',
                    'shared mount or hosted server',
                    'does not share files'):
                self.assertIn(needle, text, (rel, needle))
            for stale in ('when mounted',
                          'same home as everything else',
                          'Space host included'):
                self.assertNotIn(stale, text, (rel, stale))

    def test_ai_brief_output_refuses_overwrite(self):
        bootstrap.init(self.home)
        out = os.path.join(self.tmp.name, 'brief.md')
        self.assertEqual(bootstrap.main(
            ['ai-brief', '--home', self.home, '--output', out]), 0)
        with open(out) as f:
            self.assertIn('# TPT bootstrap brief', f.read())
        self.assertEqual(bootstrap.main(
            ['ai-brief', '--home', self.home, '--output', out]), 1)
        self.assertEqual(bootstrap.main(
            ['ai-brief', '--home', self.home, '--output', out,
             '--force']), 0)

    def test_main_init_doctor_json(self):
        self.assertEqual(bootstrap.main(
            ['init', '--home', self.home, '--json']), 0)
        self.assertEqual(bootstrap.main(
            ['doctor', '--home', self.home, '--json']), 0)

    def test_doctor_tpt_repo_unset_warns_derived(self):
        bootstrap.init(self.home)
        code, report = bootstrap.doctor(
            home=self.home, env={}, ssh_config=self.ssh_config)
        self.assertEqual(code, 0, report['problems'])
        self.assertEqual(report['tpt_repo'], bootstrap.ROOT)
        self.assertIn('derived', report['repo_source'])
        self.assertIn('TPT_REPO env is unset',
                      '\n'.join(report['warnings']))

    def test_doctor_tpt_repo_explicit_matching_clone(self):
        bootstrap.init(self.home)
        env = {'TPT_HOME': self.home, 'TPT_REPO': bootstrap.ROOT}
        code, report = bootstrap.doctor(
            home=self.home, env=env, ssh_config=self.ssh_config)
        self.assertEqual(code, 0, report['problems'])
        self.assertEqual(report['repo_source'], 'env TPT_REPO')
        self.assertNotIn('TPT_REPO env is unset',
                         '\n'.join(report['warnings']))
        brief = bootstrap.ai_brief(
            home=self.home, env=env, ssh_config=self.ssh_config)
        self.assertIn('export TPT_REPO=' + bootstrap.ROOT, brief)
        self.assertIn('TPT_REPO + TPT_HOME rules', brief)
        self.assertIn('require=True', brief)

    def test_doctor_tpt_repo_invalid_or_mismatched_fails(self):
        bootstrap.init(self.home)
        for bad in (os.path.join(self.tmp.name, 'nope'),
                    self.tmp.name):
            code, report = bootstrap.doctor(
                home=self.home,
                env={'TPT_HOME': self.home, 'TPT_REPO': bad},
                ssh_config=self.ssh_config)
            self.assertEqual(code, 1, bad)
            self.assertTrue(any('TPT_REPO' in p
                                for p in report['problems']), report)
        # Init refuses too, creating nothing.
        other = os.path.join(self.tmp.name, 'other_home')
        result = bootstrap.init(
            other, env={'TPT_REPO': self.tmp.name})
        self.assertFalse(result['ok'])
        self.assertFalse(os.path.exists(other))


if __name__ == '__main__':
    unittest.main()
