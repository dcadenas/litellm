# Rate Limits E2E Suite

Put rate-limit enforcement tests here when the primary behavior under test is a
limit being applied, reset, or bypassed across keys, teams, models, tags, or
endpoint families.

If the primary behavior is provider translation or an LLM endpoint contract, keep
the test under `tests/e2e/llm_translation/` instead.

Coverage rows for this module live in `rate_limits_coverage.yaml`. Add one row
per endpoint x parameter x provider behavior, then mark the pytest with that
exact id using `@pytest.mark.covers(...)`.
