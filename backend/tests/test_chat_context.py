from app.chat_context import prepare_chat_context


def test_selected_document_is_excerpted_within_forty_percent_and_evidence_is_untouched():
    passages = [{"text": "Retrieved passage that must remain complete."}]
    evidence = [{"text": "Company evidence must remain complete."}]
    context = {
        "rfp_passages": passages,
        "company_evidence": evidence,
        "selected_document_context": {
            "filename": "RFP.docx",
            "content": (
                "Unrelated section. " * 80 + "\n\n"
                "Relevant architecture section contains the requested architecture detail. " + ("filler " * 80)
            ),
        },
    }

    prepared = prepare_chat_context(context, "architecture", max_tokens=100)

    selected = prepared["selected_document_context"]["content"]
    assert len(selected) <= 100 * 4 * 0.4
    assert "architecture" in selected.lower()
    assert prepared["rfp_passages"] == passages
    assert prepared["company_evidence"] == evidence
