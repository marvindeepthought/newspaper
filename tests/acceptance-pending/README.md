# Pending acceptance tests

One `.txt` file per entry, one line each. Every entry runs as a strict
expected failure; when it starts passing, delete its file in the PR that
makes it pass.

- `criterion_N.txt` holds `criterion_N`: every test of that criterion.
- `criterion_N--<slug>-<hash>.txt` holds one Playwright test's full title.
- A pytest line `criterion_N test_name` names one pytest test.

Only `.txt` files are read. This README keeps the directory in git when
the list is empty.
