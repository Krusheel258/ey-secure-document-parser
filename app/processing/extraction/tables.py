"""Deterministic tabular ingestion and PII masking for CSV, XLSX, and JSON."""

import io
import json
import zipfile
from collections import Counter

import pandas as pd

from app.domain.document import DocumentType
from app.processing.models import FieldConfidence, ProcessingResult
from app.processing.privacy import pii, sensitivity

STRUCTURED_TYPES = {".csv", ".xlsx", ".json"}
MAX_INLINE_ROWS = 5000
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024


class BadStructuredFile(ValueError):
    """Raised when a CSV, XLSX, or JSON payload is malformed or unsafe."""


def _check_xlsx_budget(content: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        declared = sum(info.file_size for info in z.infolist())
        if declared > MAX_XLSX_UNCOMPRESSED_BYTES:
            raise BadStructuredFile("XlsxTooLarge")
        total = 0
        for info in z.infolist():
            with z.open(info) as entry:
                while chunk := entry.read(65536):
                    total += len(chunk)
                    if total > MAX_XLSX_UNCOMPRESSED_BYTES:
                        raise BadStructuredFile("XlsxTooLarge")


def parse(file_type: str, content: bytes) -> dict[str, pd.DataFrame]:
    """Parse structured bytes into a mapping of table name to stringified DataFrame."""
    try:
        if file_type == ".csv":
            # index_col=False: a comma at the end of each row must not shift the columns and drop the first one
            return {"csv": pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False, index_col=False)}
        if file_type == ".xlsx":
            _check_xlsx_budget(content)
            return pd.read_excel(io.BytesIO(content), sheet_name=None, dtype=str, keep_default_na=False)
        # numbers as strings: else a missing field turns 9876543210 into "9876543210.0"
        data = json.loads(content.decode("utf-8-sig"), parse_int=str, parse_float=str)
        if isinstance(data, list):
            return {"json": _frame(data)}
        # each list of records inside the object is its own table ("accounts"), so nested people are real columns
        lists = {k: v for k, v in data.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)}
        rest = {k: v for k, v in data.items() if k not in lists}
        return ({"json": _frame([rest])} if rest else {}) | {k: _frame(v) for k, v in lists.items()}
    except BadStructuredFile:
        raise
    except Exception as e:  # noqa: BLE001 Never leak raw file fragments in parser errors.
        raise BadStructuredFile(type(e).__name__) from None


def _frame(rows: list) -> pd.DataFrame:
    """Nested objects flatten to "borrower.name" columns; any list left inside a record stays one text cell."""
    return pd.json_normalize(rows).fillna("").astype(str)


def mask_table(df: pd.DataFrame, counts: Counter, tokens: pii.Tokens) -> list[dict]:
    """Detect and redact PII across columns and cells of ``df`` in place."""
    schema = []
    for col in df.columns:
        values = df[col].tolist()
        hint = pii.entity_from_header(str(col))
        entity, detected_by = pii.entity_from_numbers(values), "numbers"
        if entity and hint in pii.NUMBER_ENTITIES:
            entity = hint
        if entity is None:
            entity, detected_by = pii.entity_from_values(values), "values"
        if entity is None and hint:
            entity, detected_by = hint, "header"
        if entity:
            df[col] = [pii.mask_value(entity, v, tokens) for v in values]
            counts[entity] += sum(1 for v in values if v.strip())
        else:
            masked, found = pii.redact_texts(values, tokens)
            df[col] = masked
            counts.update(found)
            detected_by = "cells" if found else None
        schema.append({"column": _header(str(col), entity, counts, tokens), "pii_entity": entity,
                       "detected_by": detected_by})
    df.columns = [c["column"] for c in schema]
    return schema


def _header(name: str, entity: str | None, counts: Counter, tokens: pii.Tokens) -> str:
    if entity and (pii.entity_from_numbers([name]) or pii.entity_from_values([name]) == entity):
        counts[entity] += 1
        return pii.mask_value(entity, name, tokens)
    return pii.redact_strings(name, tokens, counts, pii.LABEL_ENTITIES)


def process(file_type: str, content: bytes, max_inline_rows: int = MAX_INLINE_ROWS) -> tuple[dict, dict[str, str]]:
    """Parse, mask PII, score sensitivity, and serialize a structured dataset."""
    counts, tokens = Counter(), pii.Tokens()
    tables = []
    warnings: list[str] = []
    total_rows = 0
    for name, df in parse(file_type, content).items():
        schema = mask_table(df, counts, tokens)
        row_count = len(df)
        total_rows += row_count
        truncated = row_count > max_inline_rows
        if truncated:
            warnings.append(f"table truncated to {max_inline_rows} of {row_count} rows")
        shown_df = df.iloc[:max_inline_rows] if truncated else df
        table_entry = {
            "name": pii.redact_strings(str(name), tokens, counts, pii.LABEL_ENTITIES),
            "schema": schema,
            "records": shown_df.to_dict(orient="records"),
        }
        if truncated:
            table_entry["truncated"] = True
            table_entry["total_rows"] = row_count
        tables.append(table_entry)

    level, why = sensitivity.level(set(counts) | tokens.found, "", DocumentType.STRUCTURED_DATA)
    trace = [
        {"stage": "parse", "tables": len(tables), "rows": total_rows},
        {"stage": "detect_pii", "entities": dict(counts)},
        {"stage": "tokenize", "tokens": len(tokens.originals)},
        {"stage": "sensitivity", "level": level, "rule": why},
    ]
    result = ProcessingResult(
        document_type=DocumentType.STRUCTURED_DATA,
        sensitivity_level=level,
        extracted_fields={"tables": tables},
        field_confidence={"tables": FieldConfidence(confidence=1.0, source="deterministic")},
        warnings=warnings,
        redaction_counts=dict(counts),
        processing_trace=trace,
    ).model_dump(mode="json")
    return pii.apply_level(result, tokens, level), tokens.originals
