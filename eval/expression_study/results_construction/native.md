# Construction corpus v4: native GCC/Clang and SIMD validation

Report SHA-256: `e840322360ea91a96c08ab89f501a465d4f8259c41e3b9edbed80bcf9635090b`

| Evidence | Result |
|---|---|
| Exact-bit differential cases | 88 |
| Differential statuses | {'verified': 56, 'mismatch': 32} |
| Differential false verified | 0 |
| Differential decisive accuracy | 1.000 |
| Sanitizer representatives | 11 |
| Sanitizer infrastructure errors | 0 |
| SIMD loss mutations confirmed/generated | 7/8 |
| Identity controls preserved | 4/4 |
| Duplicate ExpressionID fail-closed | True |

Correctness, emitted SIMD and speedup are separate. No timing or speedup is collected.

## SIMD families

| Family | Confirmed | Generated | Unknown | IDs preserved |
|---|---:|---:|---:|---|
| `float_add_mul` | 2 | 2 | 0 | True |
| `float_sub_div` | 2 | 2 | 0 | True |
| `double_add_sub` | 2 | 2 | 0 | True |
| `integer_add_mul` | 1 | 2 | 1 | True |

## Limitations

- Differential tests are bounded behavioral evidence, not a formal proof.
- Sanitizers run on one predeclared variant per family, not every variant.
- SIMD mutations concern emitted instructions, not speedup or runtime coverage.
- No timing or speedup is collected.
