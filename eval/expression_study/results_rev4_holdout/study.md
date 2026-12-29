# Rev4: post-freeze hold-out miniAero + miniAMR

Freeze: `da684f31d196321b6073b46566903226e6ca51a1`; protocol: `isac-rev4-miniAero-miniAMR-execution-v1`.
Selected: **1**; miniAero shortfall **3**, miniAMR shortfall **4**.
Producer: {'unknown': 1}; independently replayed decisive: **0**; verified+SIMD: **0**.
Native ordinary/alias mismatches: **0 / 0**; infrastructure errors **0**.

| Project / loop | Expected | Producer | Independent replay | Ordinary mismatch | Alias mismatch | Strict SIMD | Emitted SIMD |
|---|---|---|---|---:|---:|---|---|
| `miniAero_setupCommunication_independent_integer_reductions` | equivalent | unknown | unknown (replayed=False) | 0 | 0 | no ExpressionID | no ExpressionID |

## Ограничения

- Один выбранный loop из двух проектов; отбор зафиксирован до просмотра функций, shortfall не восполнялся вручную.
- Source label — single-agent semantics review до выполнения, не независимая человеческая разметка.
- Native differential — bounded evidence на определённых входах, не общее формальное доказательство.
- Strict SIMD и emitted vector path со scalar fallback разделены; speedup не измерялся.
