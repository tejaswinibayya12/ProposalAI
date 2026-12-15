def failed_validation_checks(results: object) -> list[dict[str, str]]:
    if not isinstance(results, dict):
        return []
    checks = results.get("checks")
    if not isinstance(checks, list):
        return []
    return [
        {
            "name": str(check.get("name") or "Unnamed validation check"),
            "detail": str(check.get("detail") or ""),
        }
        for check in checks
        if isinstance(check, dict) and check.get("passed") is False
    ]
