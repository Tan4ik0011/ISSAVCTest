// ──────────────────────────────────────────────────────────────────────────────
// e11_histogram — сложность 8
// Непрямой доступ: hist[b[i]]++  (scatter).
// Loop-carried dependence через shared histogram array.
//
// Ожидание:
//   PAR_NO_03 — diagnostic: нужны атомики или privatisation
//   НЕ parallel for — race condition
//   Возможно simd — если компилятор умеет histogram-векторизацию
//
// Проблема: паттерн-матчер определяет histogram по паттерну доступа.
// Если не определил — может ошибочно предложить parallel for.
// ──────────────────────────────────────────────────────────────────────────────

void histogram(const int* b, int* hist, int n) {
    for (int i = 0; i < n; i++) {
        hist[b[i]]++;
    }
}
