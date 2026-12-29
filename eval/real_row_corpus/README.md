# Небольшой корпус реального кода

Оригиналы LAPACK 3.12.1, Eigen 3.4.0, PolyBench/C 4.2.1-beta сохранены побайтово с лицензиями и хешами. Все десять выбранных PolyBench-файлов совпали с уже имеющимися examples/polybench после CRLF→LF.

Разметка относится к dot/update с одним общим вектором. «Не подходит» не означает невозможность иных SIMD-преобразований.

| Объект | Вид | Строки | Разметка | Почему |
|---|---|---|---|---|
| lapack_dlarf_right | original | 205–220 | computational_match | Dense real right reflector; Fortran, BLAS calls, column-major and INCV prevent direct lowering. |
| lapack_slarf_right | original | 205–220 | computational_match | FP32 counterpart; same dense right operation and unsupported representation. |
| lapack_dlarf_left | original | 189–204 | computational_match | Same dot/update on transposed storage; left backend and conversion costs must be separate. |
| lapack_slarf_left | original | 189–204 | computational_match | FP32 transposed left counterpart; annotated to cover every qualifying branch in the supplied file. |
| lapack_dgehd2_right | original | 202–205 | computational_match | DLARF1F right call inside a Hessenberg procedure; implicit first entry, inter-phase dependencies, aliasing and context need proofs. |
| lapack_dgehd2_left | original | 207–210 | computational_match | DLARF1F left call requires transposed support and proof of context; mathematical match only. |
| lapack_dlarfg | original | 139–189 | not_fit | Builds a reflector using norms, scaling and branches; no row dot/update pair. |
| eigen_householder_right | original | 151–172 | computational_match | Real specialization of C -= tau*(C*v)*v^T; v[0]=1, expression templates and workspace. |
| eigen_householder_left | original | 113–134 | computational_match | Left operation matches after transposition; production row layout does not directly support it. |
| eigen_hessenberg_right | original | 316–318 | computational_match | Right call in dependent outer decomposition; complex conjugation excluded from real pilot. |
| eigen_hessenberg_left | original | 312–314 | computational_match | Left call in dependent outer decomposition; transpose and context proofs required. |
| poly_gramschmidt_projection | original | 96–103 | computational_match | For fixed k, each remaining column has dot/update with Q[:,k]. Transposed adapter represents A update only; R output and full QR omitted. |
| poly_gemver | original | 95–112 | not_fit | Rank-two addition and matrix/vector products use different vectors; no same-vector dot-dependent matrix update. |
| poly_gesummv | original | 81–97 | not_fit | Two matrix/vector reductions with vector outputs; no matrix update. |
| poly_atax | original | 75–91 | not_fit | A^T*(A*x) writes output vectors; matrix remains unchanged. |
| poly_bicg | original | 84–96 | not_fit | Two reductions into vectors; matrix is not updated. |
| poly_gemm | original | 86–98 | not_fit | Matrix/matrix product has per-column operands, not a shared-vector row reflector. |
| poly_durbin | original | 70–98 | not_fit | Toeplitz recurrence with ordered updates; not independent row dot/update. |
| poly_jacobi | original | 74–82 | not_fit | Neighbour stencil and time dependence; unrelated to the target operation. |
| lapack_right_double | adapter | 2–9 | supported_now | Dense real right branch, INCV=1; matrix repacked column-major -> row-major. BLAS calls scalarized; zero-tail trimming omitted; workspace eliminated. Packaging/copy/BLAS costs excluded. |
| lapack_right_float | adapter | 2–9 | supported_now | Same manual layout/BLAS adaptation for SLARF, real FP32 and INCV=1; conversion and workspace costs excluded. |
| eigen_right_double | adapter | 2–10 | supported_now | Real specialization, essential vector materialized with v[start]=1. Eigen expressions and workspace replaced by scalar row passes; only prepared buffers timed. Complex specialization excluded. |
| poly_projection_double | adapter | 2–9 | supported_now | Fixed k and remaining columns only; transposed A stored as rows, Q[:,k] copied to independent vector. Coefficient must be 1 in the original projection. R[k,j] observable output is NOT represented; full QR and repacking are excluded. |

Оригиналы и адаптации имеют разные знаменатели покрытия. Никакой адаптер не заявлен как эквивалентная замена полной оригинальной функции. Стоимость упаковки, построения отражения, workspace, BLAS и пропущенные результаты указаны отдельно. Готовые буферы адаптера нельзя использовать для вывода об ускорении LAPACK/Eigen/полного QR.

Происхождение: [LAPACK](https://github.com/Reference-LAPACK/lapack/tree/v3.12.1), [Eigen](https://gitlab.com/libeigen/eigen/-/tree/3.4.0), [PolyBench авторов](https://sourceforge.net/projects/polybench/files/).

sources.json связывает версии, архивы, лицензии и файлы; labels.json содержит точные диапазоны и SHA-256. Источник служебного DLARF1F также сохранён: именно его вызывает DGEHD2 этой версии.
