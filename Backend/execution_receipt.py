"""Durable provenance of native jobs, saved before spool cleanup."""

import hashlib
import json
import time

from .atomic_json import write_json


def sha(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def retain(spool, payload, result):
    from .evidence_study import implementation_hash

    source = payload.get("original_code", "")
    candidate = payload.get("optimized_code", "")
    implementation = implementation_hash()
    origin = result.get("native_origin")
    if payload.get("measurement_phase") is not None:
        expected = native_origin(payload, payload["job_id"], implementation=implementation)
        if origin != expected:
            raise ValueError("Native runner implementation or request binding differs")
    receipt = {
        "version": "native_execution_v43",
        "job_id": payload["job_id"],
        "implementation_sha256": origin.get("implementation_sha256")
        if isinstance(origin, dict)
        else implementation,
        "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "candidate_sha256": hashlib.sha256(candidate.encode()).hexdigest(),
        "numerical_contract_sha256": (payload.get("numerical_contract") or {}).get(
            "sha256"
        ),
        "request_sha256": sha(payload),
        "native_result_sha256": sha(result),
        "native_result_keys": sorted(result),
        "measurement_protocol_sha256": sha(result.get("measurement_protocol")),
        "measurement_phase": payload.get("measurement_phase"),
        "completed_at": time.time(),
    }
    receipt["sha256"] = sha(receipt)
    write_json(
        spool / "receipts" / (payload["job_id"] + ".json"),
        {"receipt": receipt, "request": payload, "native_result": result},
    )
    return {**result, "execution_receipt": receipt}


def native_origin(payload, job_id, *, implementation=None):
    if implementation is None:
        from .evidence_study import implementation_hash

        implementation = implementation_hash()
    return {
        "implementation_sha256": implementation,
        "job_id": job_id,
        "source_sha256": hashlib.sha256(
            payload.get("original_code", "").encode()
        ).hexdigest(),
        "candidate_sha256": hashlib.sha256(
            payload.get("optimized_code", "").encode()
        ).hexdigest(),
        "numerical_contract_sha256": (payload.get("numerical_contract") or {}).get(
            "sha256"
        ),
        "measurement_phase": payload.get("measurement_phase"),
    }


def independent(doc, revision, reports):
    """New study phases require two different, contract-bound native jobs."""
    transition = doc.get("policy_transition")
    if not transition:
        return True  # Historical evidence keeps its recorded legacy provenance.
    receipts = [report.get("execution_receipt") for report in reports]
    if any(not isinstance(receipt, dict) for receipt in receipts):
        return False
    if not receipts[0].get("job_id") or receipts[0]["job_id"] == receipts[1].get("job_id"):
        return False
    if [receipt.get("measurement_phase") for receipt in receipts] != [1, 0]:
        return False
    for receipt, report in zip(receipts, reports, strict=True):
        body = {key: value for key, value in receipt.items() if key != "sha256"}
        keys = receipt.get("native_result_keys")
        if not isinstance(keys, list) or any(key not in report for key in keys):
            return False
        if (
            receipt.get("sha256") != sha(body)
            or receipt.get("native_result_sha256")
            != sha({key: report[key] for key in keys})
            or receipt.get("implementation_sha256") != transition["implementation_sha256"]
            or receipt.get("source_sha256") != doc["source_sha256"]
            or receipt.get("candidate_sha256") != revision["sha256"]
            or receipt.get("numerical_contract_sha256")
            != (doc.get("numerical_contract") or {}).get("sha256")
            or receipt.get("measurement_protocol_sha256")
            != sha(report.get("measurement_protocol"))
        ):
            return False
    return True
