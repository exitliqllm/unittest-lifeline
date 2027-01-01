"""Run unittest with a flush-on-event journal.
Usage: lifeline.py FILE [unittest args]
       lifeline.py --read FILE
"""

import json
import os
import sys
import unittest


def journal_runner(stream):
    def emit(event, **fields):
        stream.write(json.dumps({'event': event, **fields}) + '\n')
        stream.flush()

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            emit('start', test=test.id())
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            # TestCase calls stopTest in finally, even on Ctrl+C.
            if isinstance(sys.exc_info()[1], KeyboardInterrupt):
                emit('stop', test=test.id(), interrupted=True)
            else:
                emit('stop', test=test.id())

        def addFailure(self, test, err):
            super().addFailure(test, err)
            emit('failure', test=test.id(), traceback=self.failures[-1][1])

        def addError(self, test, err):
            super().addError(test, err)
            emit('error', test=test.id(), traceback=self.errors[-1][1])

        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            if err is not None:
                failure = issubclass(err[0], test.failureException)
                records = self.failures if failure else self.errors
                emit('failure' if failure else 'error', test=subtest.id(),
                     parent=test.id(), traceback=records[-1][1])

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            emit('skip', test=test.id(), reason=str(reason))

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            emit('expected_failure', test=test.id(), traceback=self.expectedFailures[-1][1])

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            emit('unexpected_success', test=test.id())

    class Runner(unittest.TextTestRunner):
        resultclass = Result

        def run(self, test):
            emit('run')
            result = super().run(test)
            emit('end', tests=result.testsRun, successful=result.wasSuccessful(),
                 stopped=result.shouldStop, skipped=len(result.skipped),
                 expected_failures=len(result.expectedFailures))
            return result

    return Runner


def report(stream):
    """Read a snapshot, keeping earlier diagnostics even if the tail is lost."""
    active = end = None
    counts = {'tests': 0, 'skipped': 0, 'expected_failures': 0}
    failed = False
    for number, line in enumerate(stream, 1):
        if end is not None:
            raise ValueError('data after end')
        if not line.endswith(b'\n'):
            print('Ignoring unfinished line', number)
            break
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise ValueError(f'invalid JSON on line {number}') from exc
        event = row['event']
        if number == 1:
            if event != 'run':
                raise ValueError('missing run marker')
            continue
        if event == 'end':
            end = row
            continue
        name = row['test']
        if not isinstance(name, str):
            raise ValueError('invalid test ID')
        if event == 'start' and active is None:
            active = name
            counts['tests'] += 1
        elif event == 'stop' and active == name:
            if row.get('interrupted') is True:
                print('KeyboardInterrupt during test:', name)
            active = None
        elif event in ('failure', 'error', 'unexpected_success'):
            failed = True
            print(f'{event}: {name}')
            if event != 'unexpected_success':
                print(row['traceback'])
        elif event == 'skip':
            counts['skipped'] += 1
        elif event == 'expected_failure':
            counts['expected_failures'] += 1
        else:
            raise ValueError(f'unexpected event on line {number}')

    if end is None:
        print('INCOMPLETE: no end record')
        if active is not None:
            print('Start without stop:', active)
        return 2
    for key, count in counts.items():
        if type(end[key]) is not int or end[key] != count:
            raise ValueError(f'inconsistent {key} count')
    if (active is not None or type(end['stopped']) is not bool
            or type(end['successful']) is not bool or end['successful'] == failed):
        raise ValueError('inconsistent end record')
    print('tests={tests} skipped={skipped} expected_failures={expected_failures} '
          'stopped={stopped} successful={successful}'.format(**end))
    if failed:
        return 1
    return 2 if end['stopped'] or not end['tests'] else 0


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--read':
        # Match stderr: a narrow log encoding must not hide later diagnostics.
        sys.stdout.reconfigure(errors='backslashreplace')
        try:
            with open(sys.argv[2], 'rb') as stream:
                return report(stream)
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            print(f'Cannot read journal: {exc}', file=sys.stderr)
            return 2

    if len(sys.argv) < 2 or sys.argv[1].startswith('-'):
        print(__doc__, file=sys.stderr)
        return 0 if sys.argv[1:] in (['-h'], ['--help']) else 2

    def private_file(path, flags):
        return os.open(path, flags, 0o600)

    try:
        stream = open(sys.argv[1], 'x', encoding='utf-8', opener=private_file)
    except OSError as exc:
        print(f'Cannot create journal: {exc}', file=sys.stderr)
        return 2

    with stream:
        sys.path.insert(0, os.getcwd())
        unittest.main(module=None, argv=[sys.argv[0], *sys.argv[2:]],
                      testRunner=journal_runner(stream))


if __name__ == '__main__':
    sys.exit(main())
