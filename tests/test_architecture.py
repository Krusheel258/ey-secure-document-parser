"""Architecture import-boundary and canonical output contract tests."""

import ast
import sys
from pathlib import Path

from app.processing import pipeline
from app.processing.extraction import tables


def test_uniform_processing_result_keys_across_all_types():
    expected_keys = {
        "document_type", "sensitivity_level", "extracted_fields", "field_confidence",
        "validation_errors", "warnings", "redaction_counts", "redacted_text", "processing_trace",
    }
    unknown_res, _ = pipeline.process_text(["Random memo with no known structure"])
    csv_res, _ = tables.process(".csv", b"amount\n100\n")
    assert set(unknown_res.keys()) == expected_keys
    assert set(csv_res.keys()) == expected_keys


def test_architecture_import_boundaries():
    """Enforce zero LLM SDK/HTTP clients outside llm/ and pure stdlib inside domain/."""
    app_root = Path(__file__).resolve().parent.parent / "app"
    forbidden_llm = {"openai", "anthropic", "google", "litellm", "groq", "ollama", "httpx", "requests", "urllib"}
    for path in app_root.rglob("*.py"):
        rel = path.relative_to(app_root)
        tree = ast.parse(path.read_text())
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        if rel.parts[0] == "domain":
            non_stdlib = [m for m in imports if m not in sys.stdlib_module_names and m != "app"]
            assert non_stdlib == [], f"domain file {rel} imports non-stdlib: {non_stdlib}"
        if not (len(rel.parts) >= 2 and rel.parts[:2] == ("processing", "llm")):
            bad = sorted(imports & forbidden_llm)
            assert bad == [], f"LLM/HTTP module {bad} imported outside app/processing/llm in {rel}"
