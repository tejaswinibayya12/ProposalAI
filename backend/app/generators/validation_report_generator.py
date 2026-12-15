from .common import docx_report


_ACTIONS = {
    "Requirements extracted": "Review the RFP extraction and add any missing requirements.",
    "Requirement IDs unique": "Assign a distinct ID to each requirement and update its references.",
    "Requirements have source reference": "Add the RFP source document for each listed requirement.",
    "Every requirement mapped": "Map each missing requirement and remove or correct mappings for unknown IDs.",
    "Matched requirements cite evidence": "Add supporting Knowledge Base citations or revise the mapping status.",
    "Every requirement has a draft response": "Add or correct the listed responses and align them with the requirement order.",
    "Answered responses cite evidence": "Add supporting citations or mark the response as needing input.",
    "Not-applicable constraints have neutral responses": "Correct the listed not-applicable responses and remove inappropriate evidence or input flags.",
    "No capability claimed for unsupported requirements": "Mark unsupported responses as needing input and verify any capability claims.",
    "Cost arithmetic reproducible": "Reconcile the recorded costs against resource rates and vendor evidence, then regenerate the estimate.",
    "All role rates available": "Provide and verify a rate for each listed role.",
    "Every costed role has a rate source": "Add an evidence source for each listed role rate.",
    "Cost currency is consistent": "Resolve missing or inconsistent currencies before combining costs.",
    "WBS task IDs unique": "Give each listed task a unique ID and update its dependencies.",
    "WBS dependencies exist": "Correct or add each referenced dependency.",
    "WBS effort positive": "Review and correct the effort for each listed task.",
    "WBS duration fits RFP timeline": "Correct dependency errors or revise the schedule, and confirm any timeline conflict with the customer.",
    "Architecture has components": "Define the architecture components and their supporting evidence.",
    "Data flows reference known components": "Correct the listed flow endpoints or add the missing components.",
    "Architecture technologies appear in evidence": "Verify the listed technologies against the RFP and Knowledge Base; cite evidence or mark assumptions.",
    "Proposal sections complete": "Add the listed missing proposal sections.",
    "Unsupported requirements disclosed in risks": "Review the listed unsupported requirements and document the associated risks.",
}

_AREAS = (
    ("RFP requirements", "rfp"),
    ("Requirement mapping", "requirement_mapping"),
    ("Draft responses", "responses"),
    ("Cost estimate", "estimation"),
    ("Work breakdown structure", "wbs"),
    ("Solution architecture", "solution_architecture"),
    ("Proposal sections and risk-section presence", "proposal"),
)


def generate(state, out_dir):
    results = state.get("validation_results") or {}
    checks = results.get("checks") or []
    failed = [check for check in checks if check.get("passed") is False]
    passed = [check for check in checks if check.get("passed") is True]
    status = "ISSUES FOUND" if failed or results.get("passed") is False else "PASSED" if checks else "NOT RUN"
    sections = [
        ("Overall", f"{status}. {len(failed)} failed check(s), {len(passed)} passed check(s)."),
        ("Scope and limitations", [
            "Validation covers only the deterministic checks listed in this report and the analysis available for this run.",
            "A passed check does not guarantee completeness, accuracy, or fitness for use. Review the RFP, evidence and deliverables before submission.",
            "The unsupported-requirements risk check tests whether a Risks section exists; it does not verify disclosure of each individual requirement.",
            "Coverage gaps and clarification questions are reported separately and are not included in the failed-check count.",
        ]),
        ("Analysis available for validation", [
            f"{label}: {'available' if state.get(key) is not None else 'not available; checks for this area were not run'}"
            for label, key in _AREAS
        ]),
    ]
    if failed:
        for index, check in enumerate(failed, 1):
            name = check.get("name") or "Unnamed validation check"
            detail = check.get("detail") or "No specific detail was recorded for this check; rerun validation for current details."
            action = _ACTIONS.get(name, "Review this check and the related source material, correct the issue, and rerun validation.")
            sections.append((f"Issue {index}: {name}", f"Finding: {detail}\nRecommended action: {action}"))
    elif status == "ISSUES FOUND":
        sections.append(("Issue details unavailable", "Validation reported issues, but no failed check details were recorded. Rerun validation."))
    elif not checks:
        sections.append(("Validation not run", "No validation checks were recorded. Run validation before using this report."))
    else:
        sections.append(("Issues", "No failed checks were recorded for the validation performed."))
    mapping = state.get("requirement_mapping")
    if mapping is None:
        sections.append(("Requirement coverage gaps", "Requirement mapping was not available; coverage gaps were not assessed."))
    else:
        coverage_gaps = [
            f"{item.get('requirement_id', 'Unknown requirement')}: {item['status'].replace('_', ' ')}."
            + (f" Notes: {item['notes']}" if item.get("notes") else "")
            for item in mapping.get("items", [])
            if item.get("status") in ("PARTIALLY_MATCHED", "UNSUPPORTED", "CLARIFICATION_REQUIRED")
        ]
        sections.append(("Requirement coverage gaps", coverage_gaps or "No partially matched, unsupported, or clarification-required mappings were recorded."))
    gap_analysis = state.get("gap_analysis")
    if gap_analysis is None:
        sections.append(("Gap analysis and open questions", "Gap analysis was not available; these findings were not assessed."))
    else:
        gaps = [
            f"{gap.get('type', 'Gap')}: {gap.get('description') or 'No description recorded.'}"
            + (f" Related requirements: {', '.join(gap['related_requirements'])}." if gap.get("related_requirements") else "")
            + (f" Suggested mitigation: {gap['mitigation']}" if gap.get("mitigation") else "")
            for gap in gap_analysis.get("gaps", [])
        ]
        questions = [f"Clarification question: {question}" for question in gap_analysis.get("clarification_questions", [])]
        sections.append(("Gap analysis and open questions", gaps + questions or "No gaps or clarification questions were recorded."))
    sections.append(("All checks", [
        {
            "check": check.get("name") or "Unnamed validation check",
            "result": "PASSED" if check.get("passed") is True else "FAILED" if check.get("passed") is False else "UNKNOWN",
            "detail": check.get("detail") or ("No additional detail recorded." if check.get("passed") is True else "No specific detail recorded; rerun validation."),
        }
        for check in checks
    ]))
    return docx_report(out_dir / "Validation_Report.docx", "Validation Report", sections)
