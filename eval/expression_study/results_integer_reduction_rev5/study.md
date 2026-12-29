# Integer scalar fission: correctness and native ExpressionID/SIMD

Protocol: `isac-integer-scalar-reduction-native-v1`

| Case | Producer | Replay | ExpressionID | SIMD | Native mismatches |
|---|---|---|---|---|---:|
| `miniAero_setupCommunication_independent_integer_reductions` | verified | verified (replayed=True) | matched | {} | 0 |

Independently replayed verified + traced SIMD on the same pair: **0/1**.

Correctness, emitted SIMD and speedup are separate. No speedup was measured.
Development and transfer roles are recorded per case; roles never alter verdicts.
