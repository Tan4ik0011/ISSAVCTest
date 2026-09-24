from __future__ import annotations

import pytest

from Backend.vector_verification_matrix import (
    FloatingPointPolicy,
    default_vector_verification_matrix,
    verification_matrix_from_dict,
    verification_matrix_to_dict,
)


def test_verification_matrix_json_round_trip_is_stable() -> None:
    matrix = default_vector_verification_matrix(
        4,
        floating_point_policy=FloatingPointPolicy.RELATIVE,
        max_ulp=None,
        relative_tolerance=1e-7,
    )

    restored = verification_matrix_from_dict(
        verification_matrix_to_dict(matrix)
    )

    assert restored == matrix


def test_verification_matrix_rejects_duplicate_case_ids() -> None:
    payload = verification_matrix_to_dict(default_vector_verification_matrix())
    payload["inputs"][1]["case_id"] = payload["inputs"][0]["case_id"]

    with pytest.raises(ValueError, match="unique"):
        verification_matrix_from_dict(payload)


def test_zero_size_case_expects_no_alias_dispatch_path() -> None:
    matrix = default_vector_verification_matrix()

    zero = next(item for item in matrix.inputs if item.size == 0)

    assert zero.expected_path == "none"


def test_lower_bound_marks_empty_iteration_domains_as_no_path() -> None:
    matrix = default_vector_verification_matrix(8, lower_bound=1)
    by_size = {
        item.size: item
        for item in matrix.inputs
        if item.case_id.startswith("size_")
    }

    assert by_size[0].expected_path == "none"
    assert by_size[1].expected_path == "none"
    assert by_size[7].expected_path == "fast"
