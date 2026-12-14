"""Brief §7.5: the integration proof. Real documents go in through the API; a spy provider records EVERY prompt the
gateway sends; no sensitive value from any document may appear in any of them."""
import json
import re
from functools import partial

from app.processing import pipeline
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers.mock import MockProvider
from synthetic.eb_bills import BESCOM_BILL, bescom_pdf
from synthetic.public_notices import GAZETTE, TITLE_NOTICE, notice_pdf
from synthetic.sale_deeds import KA_DEED, TN_DEED, deed_pdf
from tests.test_api import make_client, upload, wait_until_finished

SUMMARY = json.dumps({"title": None, "issuing_authority": None, "notice_date": None, "reference_number": None,
                      "summary": "A notice."})
SENSITIVE = ([BESCOM_BILL["name"], BESCOM_BILL["account_id"], BESCOM_BILL["address"], "Mahesh Rao", "Govind Rao",
              "Temple Street", "9876543210", "45/2"]
             + [v for d in (TN_DEED, KA_DEED) for p in d["sellers"] + d["buyers"] for v in p[1:2] + p[3:4] + p[5:7]])


def test_every_outgoing_prompt_is_free_of_pii(tmp_path):
    spy = MockProvider(SUMMARY)
    bill_missing_due_date = bescom_pdf(BESCOM_BILL | {"due_date": ""})  # a gap → the bill-fill step runs
    docs = {"bill": bill_missing_due_date, "tn_deed": deed_pdf(TN_DEED), "ka_deed": deed_pdf(KA_DEED),
            "gazette": notice_pdf(GAZETTE), "title_notice": notice_pdf(TITLE_NOTICE)}
    with make_client(tmp_path, pipeline=partial(pipeline.run_pipeline, gateway=LlmGateway(spy))) as client:
        results = {name: wait_until_finished(client, upload(client, f"{name}.pdf", pdf).json()["document_id"],
                                             timeout=30)["result"] for name, pdf in docs.items()}

    llm = {name: [s for s in r["processing_trace"] if s["stage"] == "llm"] for name, r in results.items()}
    assert [s["route"] for s in llm["gazette"]] == ["raw"]  # PUBLIC, no PII found: may go as it is
    assert [s["route"] for s in llm["title_notice"]] == ["redacted"]  # names a private seller: tokens only
    assert [s["route"] for s in llm["bill"]] == ["redacted"]
    assert llm["tn_deed"] == llm["ka_deed"] == []  # RESTRICTED: no LLM step at all
    assert len(spy.sent) >= 3  # the proof covers every call, retries included
    for system, user in spy.sent:
        prompt = f"{system}\n{user}"
        assert not [v for v in SENSITIVE if v and v in prompt]
    for name, result in results.items():  # the result is an output channel too, not only the prompt
        text = json.dumps(result)  # whole words: "9876543210" sits inside the e-Stamp no. "IN-TN43219876543210X"
        assert not [v for v in SENSITIVE if v and re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text)], name
    assert any("Ministry of Power" in user for _, user in spy.sent)  # the raw route really sent the gazette
