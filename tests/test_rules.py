import pytest

from app.core import rules
from app.core.rules import RuleFileError, Rules


class Example(Rules):
    words: list[str]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "PROCESSING", tmp_path)
    rules.load.cache_clear()
    yield tmp_path
    rules.load.cache_clear()


def test_a_misspelt_key_names_the_file_and_the_field(folder):
    (folder / "bad.yaml").write_text("words: [a]\nwrods: [b]\n")
    with pytest.raises(RuleFileError, match=r"(?s)app/processing/bad.yaml.*wrods"):
        rules.load("bad.yaml", Example)


def test_every_shipped_rule_file_loads():
    from app.core.bootstrap import check_rule_files
    check_rule_files()


def test_a_board_label_must_name_a_real_bill_field():
    from pydantic import ValidationError

    from app.processing.extraction.electricity_bill.extractor import BillRules, Board
    with pytest.raises(ValidationError, match="unknown bill fields"):
        Board(board="X", state="Y", match_any=["X"], labels={"bil_date": ["Bill Date"]})

    dup = Board(board="X", state="Y", match_any=["X"], labels={})
    with pytest.raises(ValidationError, match="duplicate board"):
        BillRules(
            charge_words=[], subtotal_words=[], credit_words=[], pii_fields={}, common_labels={},
            boards=[dup, dup],
        )
