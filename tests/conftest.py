import os

os.environ["LLM_PROVIDER"] = "mock"  # tests never call a real LLM; the spy tests pass their own MockProvider
