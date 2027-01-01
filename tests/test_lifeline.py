import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'lifeline.py'


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR', '.'))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = self.root / 'events.jsonl'
        self.cmd = [sys.executable, str(SCRIPT), self.journal.name]

    def fixture(self, body):
        source = 'import unittest\nclass Case(unittest.TestCase):\n'
        source += textwrap.indent(textwrap.dedent(body), '    ')
        (self.root / 'test_example.py').write_text(source, encoding='utf-8')

    def events(self):
        return [json.loads(line) for line in self.journal.read_text().splitlines()]

    def invoke(self, status, *args):
        proc = subprocess.run(self.cmd + list(args), cwd=self.root, timeout=10,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc.stderr

    def read(self, status):
        proc = subprocess.run([sys.executable, str(SCRIPT), '--read', self.journal.name],
                              cwd=self.root, timeout=10, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, (proc.stdout, proc.stderr))
        return proc.stdout + proc.stderr

    def test_killed_before_summary(self):
        self.fixture('''
            def test_a(self):
                self.fail('earlier failure')
            def test_b(self):
                import pathlib, time
                pathlib.Path('ready').touch()
                time.sleep(60)
        ''')
        with subprocess.Popen(self.cmd, cwd=self.root, stderr=subprocess.PIPE) as p:
            try:
                deadline = time.monotonic() + 10
                while not (self.root / 'ready').exists():
                    if p.poll() is not None or time.monotonic() > deadline:
                        self.fail('second test did not start')
                    time.sleep(.01)
                live = self.events()
            finally:
                p.kill()
                _, stderr = p.communicate(timeout=5)
        self.assertNotIn(b'earlier failure', stderr)
        self.assertEqual(live, self.events())
        self.assertEqual([r['event'] for r in live],
                         ['run', 'start', 'failure', 'stop', 'start'])
        self.assertIn('AssertionError: earlier failure', live[2]['traceback'])
        self.assertIn('test_example.py', live[2]['traceback'])
        self.assertEqual(live[-1]['test'], 'test_example.Case.test_b')
        output = self.read(2)
        self.assertIn('AssertionError: earlier failure', output)
        self.assertIn('INCOMPLETE', output)
        self.assertIn('Start without stop: test_example.Case.test_b', output)
        self.assertEqual(live, self.events())

    def test_keyboard_interrupt_during_case(self):
        self.fixture("""
            def test_a(self): self.fail('earlier failure')
            def test_b(self): raise KeyboardInterrupt
        """)
        proc = subprocess.run(self.cmd, cwd=self.root, timeout=10, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b'KeyboardInterrupt', proc.stderr)
        self.assertEqual(self.events()[-1], {'event': 'stop', 'interrupted': True,
                                             'test': 'test_example.Case.test_b'})
        output = self.read(2)
        self.assertIn('AssertionError: earlier failure', output)
        self.assertIn('KeyboardInterrupt during test: test_example.Case.test_b', output)
        self.assertIn('INCOMPLETE', output)
        self.assertNotIn('Start without stop', output)

    def test_interrupt_between_cases_does_not_blame_last_test(self):
        self.fixture("""
            def test_a(self): pass
            @classmethod
            def tearDownClass(cls): raise KeyboardInterrupt
        """)
        proc = subprocess.run(self.cmd, cwd=self.root, timeout=10, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b'KeyboardInterrupt', proc.stderr)
        self.assertEqual(self.events()[-1], {'event': 'stop', 'test': 'test_example.Case.test_a'})
        self.assertEqual(self.read(2).strip(), 'INCOMPLETE: no end record')

    def test_reader_output_encoding(self):
        self.fixture("""
            def test_amount(self): self.fail('expected €42')
            def test_café(self):
                import os
                os._exit(17)
        """)
        for status, args in [(1, ['test_example.Case.test_amount']), (17, [])]:
            run = subprocess.run(self.cmd + args, cwd=self.root, timeout=10,
                                 capture_output=True)
            self.assertEqual(run.returncode, status, run.stderr)
            original = self.journal.read_bytes()
            for encoding in ('ascii', 'utf-8'):
                with self.subTest(status=status, encoding=encoding):
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPT), '--read', self.journal.name],
                        cwd=self.root, timeout=10, capture_output=True, encoding=encoding,
                        env=dict(os.environ, PYTHONIOENCODING=encoding + ':strict'))
                    self.assertEqual(proc.returncode, 1 if status == 1 else 2, proc.stderr)
                    self.assertEqual(proc.stderr, '')
                    amount, name = (r'\u20ac42', r'caf\xe9') if encoding == 'ascii' else ('€42', 'café')
                    self.assertIn('AssertionError: expected ' + amount, proc.stdout)
                    if status == 1:
                        self.assertIn('successful=False', proc.stdout)
                    else:
                        self.assertIn('INCOMPLETE', proc.stdout)
                        self.assertIn('Start without stop: test_example.Case.test_' + name,
                                      proc.stdout)
                    self.assertEqual(self.journal.read_bytes(), original)
            self.journal.unlink()

    def test_subtests(self):
        self.fixture('''
            def test_loop(self):
                for i in range(3):
                    with self.subTest(i=i):
                        if i == 1:
                            self.fail('one')
                        if i == 2:
                            raise ValueError('two')
        ''')
        self.assertIn('FAILED', self.invoke(1, 'discover', '-v'))
        _, start, fail, error, stop, end = self.events()
        self.assertEqual(fail['event'], 'failure')
        self.assertIn('i=1', fail['test'])
        self.assertEqual(error['event'], 'error')
        self.assertIn('ValueError: two', error['traceback'])
        self.assertEqual(error['parent'], start['test'])
        self.assertEqual(stop['event'], 'stop')
        output = self.read(1)
        self.assertIn('failure: ' + fail['test'], output)
        self.assertIn('error: ' + error['test'], output)
        self.assertIn('ValueError: two', output)
        self.assertFalse(end['successful'])

    def test_fixture_error_without_test_start(self):
        self.fixture('''
            @classmethod
            def setUpClass(cls):
                raise RuntimeError('fixture broke')
            def test_unused(self): pass
        ''')
        # The standard CLI can return a distinct status when zero tests run.
        baseline = subprocess.run([sys.executable, '-m', 'unittest'], cwd=self.root,
                                  capture_output=True, timeout=10)
        self.assertNotEqual(baseline.returncode, 0)
        self.assertIn(b'fixture broke', baseline.stderr)
        self.invoke(baseline.returncode)
        _, error, end = self.events()
        self.assertIn('setUpClass', error['test'])
        self.assertIn('RuntimeError: fixture broke', error['traceback'])
        self.assertEqual(end['tests'], 0)
        self.assertIn('RuntimeError: fixture broke', self.read(1))
        self.assertFalse(end['successful'])

    def test_failfast(self):
        self.fixture('''
            def test_a(self): self.fail('stop here')
            def test_b(self): pass
        ''')
        self.invoke(1, '-f')
        end = self.events()[-1]
        self.assertTrue(end['stopped'])
        self.assertIn('stopped=True successful=False', self.read(1))
        self.assertEqual(end['tests'], 1)

    def test_named_tests(self):
        self.fixture('''
            def test_a(self): self.fail('not selected')
            @unittest.skip('later')
            def test_b(self): pass
            @unittest.expectedFailure
            def test_c(self): self.fail('known')
            def test_d(self): pass
        ''')
        self.invoke(0, *['test_example.Case.test_' + c for c in 'bcd'])
        self.assertEqual(self.events()[-1], dict(event='end', tests=3,
                         successful=True, stopped=False, skipped=1, expected_failures=1))
        self.assertIn('tests=3 skipped=1 expected_failures=1 stopped=False successful=True',
                      self.read(0))
        if os.name == 'posix':
            self.assertEqual(self.journal.stat().st_mode & 0o077, 0)

    def test_unexpected_success(self):
        self.fixture('''
            @unittest.expectedFailure
            def test_a(self): pass
        ''')
        self.invoke(1)
        self.assertEqual(self.events()[2]['event'], 'unexpected_success')
        self.assertIn('unexpected_success: test_example.Case.test_a', self.read(1))
        self.assertFalse(self.events()[-1]['successful'])

    def test_preserves_existing_journal(self):
        self.journal.write_bytes(b'prior run')
        self.assertIn('Cannot create journal', self.invoke(2))
        self.assertEqual(self.journal.read_bytes(), b'prior run')

    def test_nonpassing_outcomes_survive_abrupt_exit(self):
        self.fixture('''
            @unittest.skip('not available')
            def test_a(self): pass
            @unittest.expectedFailure
            def test_b(self): self.fail('known regression')
            def test_c(self):
                with self.subTest(i=1):
                    self.skipTest('missing input')
            def test_d(self):
                import os
                os._exit(17)
        ''')
        self.invoke(17, '-b')
        rows = self.events()
        self.assertEqual(rows[-1], dict(event='start', test='test_example.Case.test_d'))
        self.assertNotIn('end', [r['event'] for r in rows])
        outcomes = [r for r in rows if r['event'] in ('skip', 'expected_failure')]
        self.assertEqual([r['event'] for r in outcomes], ['skip', 'expected_failure', 'skip'])
        self.assertEqual(outcomes[0]['test'], 'test_example.Case.test_a')
        self.assertEqual(outcomes[0]['reason'], 'not available')
        self.assertEqual(outcomes[1]['test'], 'test_example.Case.test_b')
        self.assertIn('AssertionError: known regression', outcomes[1]['traceback'])
        self.assertIn('i=1', outcomes[2]['test'])
        self.assertEqual(outcomes[2]['reason'], 'missing input')
        self.assertIn('Start without stop: test_example.Case.test_d', self.read(2))

    def test_empty_discovery(self):
        baseline = subprocess.run([sys.executable, '-m', 'unittest'], cwd=self.root,
                                  capture_output=True, timeout=10)
        self.invoke(baseline.returncode)
        self.assertIn('tests=0', self.read(2))

    def test_stopped_success(self):
        self.fixture("""
            def run(self, result):
                super().run(result)
                result.stop()
            def test_a(self): pass
            def test_b(self): pass
        """)
        self.invoke(0)
        self.assertIn('stopped=True successful=True', self.read(2))

    def test_torn_and_invalid_tail_keep_prior_failure(self):
        self.fixture("def test_a(self): self.fail('keep me')")
        self.invoke(1)
        data = self.journal.read_bytes()
        self.journal.write_bytes(data[:-1])  # even valid JSON needs its terminating newline
        output = self.read(2)
        self.assertIn('AssertionError: keep me', output)
        self.assertIn('Ignoring unfinished line', output)
        self.assertIn('INCOMPLETE', output)
        self.journal.write_bytes(data[:data.rindex(b'{')] + b'bad json\n')
        output = self.read(2)
        self.assertIn('AssertionError: keep me', output)
        self.assertIn('invalid JSON on line 5', output)

    def test_missing_and_empty_journal(self):
        self.assertIn('Cannot read journal', self.read(2))
        self.assertFalse(self.journal.exists())
        self.journal.touch()
        self.assertIn('INCOMPLETE', self.read(2))

    def test_inconsistent_success(self):
        self.fixture('def test_a(self): pass')
        self.invoke(0)
        run, start, stop, end = self.events()
        for rows in ([run, start, end], [run, start, stop, end, run],
                     [run, start, stop, dict(end, tests=2)],
                     [run, start, stop, dict(end, skipped=1)],
                     [run, start, stop, dict(end, successful=1)],
                     [run, start, dict(start, event='unexpected_success'), stop, end]):
            with self.subTest(rows=rows):
                self.journal.write_text(''.join(json.dumps(r) + '\n' for r in rows))
                self.assertIn('Cannot read journal', self.read(2))
