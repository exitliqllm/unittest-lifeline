# unittest-lifeline

A test fails five minutes in. Another test hangs an hour later. The job gets
killed before `unittest` prints the first traceback. Lifeline writes that
traceback to disk as soon as unittest reports the failure.

Copy `lifeline.py` somewhere outside the suite. From the project under test,
put a **new** journal path before your usual `python -m unittest` arguments:

```sh
python3 /path/to/lifeline.py run.jsonl discover -s tests -v
```

No dependencies. The standard text runner still prints its report and
unittest sets the exit status. Existing files are never overwritten. For CI,
choose a path you can collect even on timeout. Keep it private: tracebacks,
skip reasons, test names, subtest parameters and buffered output may contain secrets.

Read the journal while tests are running or after a kill:

```sh
python3 /path/to/lifeline.py --read run.jsonl
```

This reads a snapshot without importing your tests. It prints failures and
errors with tracebacks, plus any unexpected successes. If the second test
was killed after the first failed, look below the traceback for:

```text
INCOMPLETE: no end record
Start without stop: test_example.Case.test_b
```

Ctrl+C can still produce a `stop` as unittest unwinds. When `stopTest`
runs with a pending `KeyboardInterrupt`, the stop record includes
`interrupted: true` and the reader prints `KeyboardInterrupt during test:`
with the test ID. An interrupt between cases (e.g. in `tearDownClass`)
doesn't implicate the last test. This doesn't install a signal handler or
change `unittest --catch` behaviour.

Reader exit codes (separate from the `unittest` process status):

- `0`: successful, not stopped, at least one test started. Skips and expected
  failures count toward the summary, so this can include an all-skipped suite.
- `1`: the runner returned a failing result, including failfast, unexpected
  success or a fixture error before any test started.
- `2`: incomplete or unreadable journal, inconsistent summary, or a successful
  result with zero tests or an early stop. An incomplete run takes precedence
  even when a failure was already recorded.

If your log encoding cannot display a character, `--read` escapes it (e.g.
`€` becomes `\u20ac` on ASCII output). The journal itself is unchanged.

The reader ignores an unterminated final line. It stops at malformed JSON
without discarding earlier diagnostics. Only read trusted journals: test
output goes straight to your terminal. This is not a full schema validator.

Each event is a flushed JSON line. `run` marks the start of execution **after
discovery**. `start` and `stop` bracket individual test cases; an unmatched
start is a lead, not proof of what hung. `failure` and `error` include the
formatted traceback and test ID. Failed subtests include `parent`; a fixture
error can occur outside any case. `unexpected_success` has no traceback.
A `skip` records the test or subtest ID and `reason`; `expected_failure`
records the test ID and `traceback`. Both events are flushed as they occur
and counted in `end`. Neither counts as a run failure. A missing event in
an interrupted journal does not prove that a test passed.

No `end` means no final result. An `end` means the runner returned, not that
all tests ran: check `stopped` (e.g. failfast), `tests` and `successful`.
A stop event alone does not indicate success. The file is flushed, not
fsynced; this is for process interruption, not power loss. Use one process
per file. There is no timeout mechanism or automatic upload.

Run the integration tests with `python3 -m unittest discover -s tests -v`.
They include killing a real subprocess while its second test is sleeping.
