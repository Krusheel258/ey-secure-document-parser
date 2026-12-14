import os

os.environ["LLM_PROVIDER"] = "mock"  # tests never call a real LLM; the spy tests pass their own MockProvider
os.environ["DATABASE_URL"] = ""  # in-memory stores; tests/test_postgres.py uses TEST_DATABASE_URL on purpose
