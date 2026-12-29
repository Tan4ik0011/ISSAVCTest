# Integer scalar fission: correctness and native ExpressionID/SIMD

Protocol: `isac-integer-scalar-reduction-native-v1`

| Case | Producer | Replay | ExpressionID | SIMD | Native mismatches |
|---|---|---|---|---|---:|
| `miniMD_setup_pbc_flags_even_odd_fission` | unknown | unknown (replayed=False) | None | {} | 0 |
| `miniTri_permute_three_copies_even_odd_fission` | unknown | unknown (replayed=False) | None | {} | 0 |
| `BabelStream_Futhark_float_init_arrays_even_odd_fission` | unknown | unknown (replayed=False) | None | {} | 0 |
| `BabelStream_SYCL2020_double_init_arrays_even_odd_fission` | unknown | unknown (replayed=False) | None | {} | 0 |

Independently replayed verified + traced SIMD on the same pair: **0/4**.

Correctness, emitted SIMD and speedup are separate. No speedup was measured.
Development and transfer roles are recorded per case; roles never alter verdicts.
