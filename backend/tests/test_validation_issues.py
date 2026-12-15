from app.validation_results import failed_validation_checks


def test_failed_validation_checks_include_failed_names_and_details():
    results = {
        "passed": False,
        "checks": [
            {"name": "Requirement evidence", "passed": False, "detail": "uncited: REQ-002"},
            {"name": "Timeline fit", "passed": True, "detail": ""},
        ],
    }

    assert failed_validation_checks(results) == [
        {"name": "Requirement evidence", "detail": "uncited: REQ-002"},
    ]


def test_failed_validation_checks_are_empty_when_validation_passes():
    assert failed_validation_checks({"passed": True, "checks": [
        {"name": "Requirement evidence", "passed": True, "detail": ""},
    ]}) == []
