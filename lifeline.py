"""Run unittest with a flush-on-event journal. Usage: lifeline.py FILE [unittest args]."""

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


def main():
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
