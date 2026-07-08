# e2e coverage registry

This registry is the **denominator** for e2e test coverage: the set of endpoint,
parameter, and provider behaviors we want covered, one row per behavior. It is
checked into the repo so coverage is a number we can track instead of a guess.

## The model

A **cell** is one customer-noticeable endpoint x parameter x provider behavior a
single e2e test can assert pass/fail on. For example:

```yaml
- id: rate_limits.chat_completions.proxy.key_rpm_limit
  module: rate_limits
  endpoint: /chat/completions
  parameter: key_rpm_limit
  provider: proxy
  tier: P0
  assertions: [blocks]
  source: "proxy/auth/user_api_key_auth.py"
  rationale: "Virtual-key RPM limit should block extra chat completions requests."
```

Coverage is:

```
covered endpoint x parameter x provider cells / total registered cells
```

The collector also reports a simple test count by module:

```
unique pytest tests with a covers marker for that module
```

New rows should live next to the owning suite in a module-owned file:

```
tests/e2e/<module>/<module>_coverage.yaml
```

Examples:

```
tests/e2e/llm_translation/llm_translation_coverage.yaml
tests/e2e/rate_limits/rate_limits_coverage.yaml
tests/e2e/management/management_coverage.yaml
```

The historical rows in `tests/e2e/coverage_registry/*.yaml` still load, but new
module work should use the module-owned file. Folder location is ownership only;
the YAML row fields define the metric.

Rows validate against the discriminated union in `schema.py`, so a rate-limit row
cannot carry LLM-only fields and vice versa. Existing `llm` rows with
`subject_endpoint` of `chat_completions`, `messages`, or `responses` roll up to
`Core LLMs`; all other LLM endpoints roll up to `Non-Core LLMs`.

A test declares what it covers with a marker:

```python
@pytest.mark.covers("llm.chat_completions.openai.tool_use.stream.works")
def test_openai_streaming_tool_calls(self) -> None:
    ...
```

## The number

`collector.py` diffs the registry denominator against `@pytest.mark.covers(...)`
markers and reports coverage per module and endpoint. It is static: a collect-only
pass reads the markers, so it runs no test and needs no live proxy. Whether a
covered cell currently passes or fails is a separate, live concern.

```
cd tests/e2e && PYTHONPATH=. python -m coverage_registry.collector
```

Use `--format loki` after the e2e pytest run in the same Kubernetes job/pod to print
structured stdout lines for Loki:

```
cd tests/e2e && PYTHONPATH=. python -m coverage_registry.collector --format loki --strict
```

This emits exactly one `COVERAGE_TOTAL` line and one `COVERAGE_MODULE` line per module
in `MODULE_ORDER`, in that order. Loki uses log-safe `module=` labels from
`LOKI_MODULE_LABELS` (`core_llms`, `management_ui`, etc.) so existing JSON and
Prometheus consumers keep their human-readable module names unchanged. The same
lines include `tests=` so dashboards can show coverage percent next to test count.

The headline is overall coverage. The collector also lists markers that point at ids
not in the registry, so a typo or an unenumerated behavior surfaces instead of being
silently dropped.

Use strict mode in CI once existing draft markers are reconciled:

```
cd tests/e2e && PYTHONPATH=. python -m coverage_registry.collector --strict
```

Strict mode exits non-zero on `@pytest.mark.covers(...)` ids that are not checked into
the registry. Add `--fail-on-collection-errors` when the job should also fail on pytest
collection errors.

## How to add or update coverage

1. Pick the owning module folder. For a rate-limit bug on `/chat/completions`, use
   `tests/e2e/rate_limits/rate_limits_coverage.yaml`.
2. Add one row per endpoint x parameter x provider behavior you care about. Do not
   add a broad row like "rate limiting works"; add a specific row like
   `/chat/completions x key_rpm_limit x proxy`.
3. Add or update the pytest and mark it with the exact row id:

   ```python
   @pytest.mark.covers("rate_limits.chat_completions.proxy.key_rpm_limit")
   def test_chat_completions_key_rpm_limit_blocks_extra_request(...) -> None:
       ...
   ```

4. Run the collector in strict mode:

   ```
   cd tests/e2e && PYTHONPATH=. python -m coverage_registry.collector --strict
   ```

5. If strict mode reports an orphan marker, either fix the marker typo or add the
   missing YAML row. If coverage is lower than expected, the test probably lacks a
   marker for the row it covers.

Do not count code paths by guessing from filenames. The only source of truth is:
registered YAML rows for the denominator, and pytest `covers` markers for the
numerator.

## Status: this is a draft for review

The cells were enumerated from the codebase and the tiers are a first proposal. Known
things to settle before treating the set as final:

- tiers are proposed, not signed off; 125 P0 is a lot to prove fail-before-fix, so P0 may
  want tightening
- a few cells need a support check or a prune (for example `llm.embeddings.anthropic.*`
  and `reliability.perf.throughput.under_slo`)
- auth is covered in two places (`other.auth.*` and the mgmt authz assertions); the
  boundary needs a decision, and the auth cluster may deserve promotion to its own module
- the P2 "niche" cells each stand in for a large tail of integrations/providers by design,
  so the denominator is deliberately P0-weighted rather than a full inventory
