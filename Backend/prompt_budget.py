"""Bound advisory diagnostics; executable contracts and replay never enter here."""

import copy


def metrics(value):
    """Keep numeric facts and trust labels; disclose omitted advisory detail."""
    if isinstance(value, dict):
        return {key: metrics(item) for key, item in value.items()}
    if isinstance(value, list):
        result = [metrics(item) for item in value[:4]]
        if len(value) > 4:
            result.append({"advisory_items_omitted": len(value) - 4})
        return result
    if isinstance(value, str) and len(value) > 160:
        return value[:160] + f" [advisory text omitted: {len(value) - 160} chars]"
    return copy.deepcopy(value)


def coverage(value):
    fields = (
        "family",
        "route",
        "requests",
        "mean_public_reward",
        "median_public_cost",
        "distinct_token_bodies",
        "duplicates",
    )
    return {
        "version": value.get("version"),
        "fields": fields,
        "actions": [
            [row.get(field) for field in fields] for row in value.get("actions", [])
        ],
        "scope": "All action counts retained; public rewards are not final acceptances.",
    }
