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
test names, subtest parameters and buffered output may contain secrets.

Read the journal while tests are running or after a kill:

```sh
python3 - run.jsonl <<'PY'
import json, sys
with open(sys.argv[1], 'rb') as f:
    for line in f:
        if not line.endswith(b'\n'):
            break  # interrupted write
        row = json.loads(line)
        if 'traceback' in row:
            print(row['test'], row['traceback'], sep='\n')
PY
```

Each event is a flushed JSON line. `run` marks the start of execution **after
discovery**. `start` and `stop` bracket individual test cases; an unmatched
start is a lead, not proof of what hung. `failure` and `error` include the
formatted traceback and test ID. Failed subtests include `parent`; a fixture
error can occur outside any case. `unexpected_success` has no traceback.
Skips and expected failures are counted in `end`, not individually logged.

No `end` means no final result. An `end` means the runner returned, not that
all tests ran: check `stopped` (e.g. failfast), `tests` and `successful`.
A stop event alone does not indicate success. The file is flushed, not
fsynced; this is for process interruption, not power loss. Use one process
per file. There is no timeout mechanism or automatic upload.

Run the integration tests with `python3 -m unittest discover -s tests -v`.
They include killing a real subprocess while its second test is sleeping.
