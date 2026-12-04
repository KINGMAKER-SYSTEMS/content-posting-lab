# Opt-in measurements

The post-render timing loops are diagnostics, not correctness tests or portable
performance budgets. They live outside pytest's `testpaths = tests` and do not
run with the backend suite.

From the repository root, using the backend test environment:

```sh
python -m benchmarks.post_render_costs
```

This runs 500 status reads, 100 legacy output verifications and 1,000 receipt
authentications against temporary test-owned fixtures, prints the median and
maximum milliseconds, and removes the temporary stores on exit. It requires the
test dependencies but does not encode media or call providers. Exceptions still
fail the command; timings alone do not imply a pass/fail budget.

The optional source-byte fixture exporter remains explicitly gated in pytest:

```sh
G1_FIXTURE_EXPORT_DIR=/path/to/fixture-output pytest -q tests/test_source_byte_facts.py::test_export_actual_pair_controls
```

Without that variable the exporter is reported as **skipped**, before generating
media. With it, the exporter checks the measured audio counts and fact statuses
before writing the four owned MP4/JSON controls. The visual evidence is synthetic,
not production QA. Use a dedicated output directory; matching filenames are
replaced.
