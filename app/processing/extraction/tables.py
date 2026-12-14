"""Structured files (CSV / XLSX / JSON) → tables → PII columns masked. Deterministic, no LLM (brief §4.3)."""

import io
import json
from collections import Counter

import pandas as pd

from app.domain.document import DocumentType
from app.processing.privacy import pii, sensitivity

STRUCTURED_TYPES = {".csv", ".xlsx", ".json"}


def parse(file_type: str, content: bytes) -> dict[str, pd.DataFrame]:
    """Every format becomes {table name: DataFrame of strings}.
    str keeps leading zeros and stops 9876543210 → 9.87e9."""
    if file_type == ".csv":
        return {"csv": pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False)}
    if file_type == ".xlsx":
        return pd.read_excel(io.BytesIO(content), sheet_name=None, dtype=str, keep_default_na=False)
    # else a missing field turns 9876543210 into "9876543210.0"
    data = json.loads(content, parse_int=str, parse_float=str)
    # shortcut: nested objects flatten to "address.city" columns; lists stay one text cell and get the cell scan
    return {"json": pd.json_normalize(data if isinstance(data, list) else [data]).fillna("").astype(str)}


def mask_table(df: pd.DataFrame, counts: Counter, tokens: pii.Tokens) -> list[dict]:
    """The data decides, cheapest check first: long numbers → value vote (model) → header as a last resort.
    Any of those masks the whole column (catching cells the model missed); otherwise each cell is scanned."""
    schema = []
    for col in df.columns:
        values = df[col].tolist()
        hint = pii.entity_from_header(str(col))  # only names or backs up what the data says: a header can lie
        entity, detected_by = pii.entity_from_numbers(values), "numbers"
        if entity and hint in pii.NUMBER_ENTITIES:
            entity = hint  # data says "ID column", header says which kind: Aadhaar gets every digit masked, not a token
        if entity is None:
            entity, detected_by = pii.entity_from_values(values), "values"
        if entity is None and hint:
            entity, detected_by = hint, "header"  # data found nothing: addresses, pincodes, an empty column
        if entity:
            df[col] = [pii.mask_value(entity, v, tokens) for v in values]
            counts[entity] += sum(1 for v in values if v.strip())
        else:
            # shortcut: NER on every cell is slow for 100k-row files; batch it (BatchAnalyzerEngine) at the scale step
            found = Counter()
            masked = []
            for v in values:
                text, c = pii.redact_text(v, tokens) if v.strip() else (v, Counter())
                masked.append(text)
                found += c
            df[col] = masked
            counts.update(found)
            detected_by = "cells" if found else None
        schema.append({"column": _header(str(col), entity, counts, tokens), "pii_entity": entity,
                       "detected_by": detected_by})
    df.columns = [c["column"] for c in schema]  # record keys = the redacted headers
    return schema


def _header(name: str, entity: str | None, counts: Counter, tokens: pii.Tokens) -> str:
    """A CSV without a header row makes its first data row the column names: a header can be PII too.
    One that looks like its own column's values is masked like them; any other is scanned like free text."""
    if entity and (pii.entity_from_numbers([name]) or pii.entity_from_values([name]) == entity):
        counts[entity] += 1
        return pii.mask_value(entity, name, tokens)
    return pii.redact_strings(name, tokens, counts, pii.LABEL_ENTITIES)  # a name header: caught above


def process(file_type: str, content: bytes) -> tuple[dict, dict[str, str]]:
    """Returns (result with tokens, token → original for the vault)."""
    counts, tokens = Counter(), pii.Tokens()
    tables = []
    for name, df in parse(file_type, content).items():
        schema = mask_table(df, counts, tokens)
        # shortcut: masked rows live in doc.result (memory); for big files write them to the FileStore instead
        # sheet names too
        tables.append({"name": pii.redact_strings(str(name), tokens, counts, pii.LABEL_ENTITIES), "schema": schema,
                       "records": df.to_dict(orient="records")})
    level, why = sensitivity.level(set(counts) | tokens.found, "", DocumentType.STRUCTURED_DATA)
    trace = [
        {"stage": "parse", "tables": len(tables), "rows": sum(len(t["records"]) for t in tables)},
        {"stage": "detect_pii", "entities": dict(counts)},
        {"stage": "tokenize", "tokens": len(tokens.originals)},
        {"stage": "sensitivity", "level": level, "rule": why},
    ]
    result = {"document_type": DocumentType.STRUCTURED_DATA, "sensitivity_level": level,
              "extracted_fields": {"tables": tables},
              "field_confidence": {"tables": {"confidence": 1.0, "source": "deterministic"}},  # parsed, not guessed
              "redaction_counts": dict(counts), "processing_trace": trace}
    return pii.apply_level(result, tokens, level), tokens.originals  # the level's redaction rules, as for PDFs
