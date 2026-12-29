# expression-fission-corpus-v5: native GCC/Clang and SIMD validation

Report SHA-256: `ccd4585ad476acd637b204a1d0f855eea790aa0a1d5cbfabc03437346c378593`

| Evidence | Result |
|---|---|
| 64-bit bit-state checksum differential cases | 28 |
| Valid native input executions | 784 |
| Alias input executions | 100 |
| Restrict pairs / forbidden alias executions | 3 / 0 |
| Differential statuses | {'verified': 17, 'mismatch': 11} |
| Differential false verified | 0 |
| Differential decisive accuracy | 1.000 |
| Sanitizer representatives | 28 |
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

- Restrict pairs never receive alias inputs; executed valid inputs are counted explicitly.
- Differential tests are bounded behavioral evidence, not a formal proof.
- Sanitizers run on one predeclared variant per family, not every variant.
- SIMD mutations concern emitted instructions, not speedup or runtime coverage.
- No timing or speedup is collected.
