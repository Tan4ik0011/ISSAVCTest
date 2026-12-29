# Типизированный IR и 50 неизменённых интернет-исходников — 02.10.2026

Реализован отдельный AST-маршрут `projection_region.typed.v2`: dot → масштабирование → отдельная запись коэффициента → зависимое обновление. На шести собственных контрольных функциях кандидаты автоматически построены и корректны; среди 50 внешних исходников безопасной замены нет. Исходники сохранены побайтно, без исправлений и адаптации алгоритмов.

## Покрытие и единицы подсчёта

| Набор | Исходные файлы | Допустимо до → после | Корректные кандидатные замены | Принято по ускорению |
|---|---:|---:|---:|---:|
| Внешний учебный/любительский C/C++ | 50 | 0 → 0 | 0; кандидаты не разрешены | 0 |
| Собственные положительные контроли | 6 | 0 → 6 | 6 | 0 из 24 контекстов |

«До» для новых контролей — hardened region.v1, не совпадение с релизным хешем. Четыре контроля использованы при разработке; два написаны после фиксации правила, но тем же автором. Они не выдаются за независимо найденные внешние реализации. Число исходных реализаций не увеличивается от двух точностей, переименований, численных исполнений или повторных компиляций.

Внешний набор: **50 файлов, 6 групп репозитория/gist, 14 C и 36 C++**, 307 AST-циклов. Это не 50 независимых авторов или алгоритмов. Выбор широких численных циклов согласован с пользователем; положительная доля для этого набора заранее не гарантировалась.

## Новый IR и проверка всей функции

Значение коэффициента отделено от его записи. IR хранит последовательность типизированных выражений, группировку, преобразования и промежуточные присваивания. Обновление может использовать значение более высокой точности, чем записанный коэффициент; скаляры, наблюдаемые после области, сохраняют последнее исходное значение. Dot внутри каждой полосы суммируется в исходном порядке строк.

**216 проверочных сборок, 4,852,224 численных исполнений**: 6 функций × 2 типа × 3 padding × GCC/Clang × optimized/ASan+UBSan/forced fallback. Сравниваются все четыре владеющих буфера, включая выходы окружения и общий вектор. Проверены хвосты, смещения, все пары пересечений и принудительный исходный путь.

Отдельные счётчики: пустые столбцы — 2,830,464; нулевой dot — 1,213,056; их сочетание — 707,616. Эти группы пересекаются и не суммируются как новые реализации. Проверены ненулевые seed, NaN/Inf-масштабы, отрицательный ноль и промежуточное float-округление. Обязательного нулевого коэффициента при m=0 не предполагается; пустые столбцы дополнительно проверены побитово.

Допуски: double `atol=1e-12, rtol=1e-10`; float `atol=1e-6, rtol=1e-5`. Новая проверка — проекция/обновление и всё её окружение, а не полный QR. Прежняя проверка A/R/Q полной MGS остаётся отдельным историческим этапом.

| Контроль | Найдено → допустимо → корректно заменено → ускорение | Категория |
|---|---|---|
| simple | да → да → да → не подтверждено | использован при разработке |
| mixed | да → да → да → не подтверждено | использован при разработке |
| unscaled_store | да → да → да → не подтверждено | использован при разработке |
| local | да → да → да → не подтверждено | использован при разработке |
| heldout_product_rounding | да → да → да → не подтверждено | после фиксации; тот же автор |
| heldout_multistage | да → да → да → не подтверждено | после фиксации; тот же автор |

## Полное время и сохранение исходника

**192 конфигурации измерений**, 144 отдельных процессов, 576 парных серии по 31 паре. Геометрии: 256×192, padding 3; 1024×512, padding 1. Оба типа и компилятора, три запуска, два профиля, два scope: полная функция с guard/подготовкой/окружением и allocation+initialization+function+free. Дополнительно 96 контролей порчи четырёх выходных буферов.

Статусы отдельных серий: {'unstable': 254, 'confirmed_gain': 322}. Все 576 окон нагрузки допустимы. Однако каждый из 24 контекстов содержит нестабильные серии; **0/24** проходят полный критерий. Исходник выбран во всех контекстах; неудачные и шумные серии не удалялись. Это не доказывает отсутствие ускорения на других размерах/окружениях.

Критерий сохранён: confirmed_gain для обоих компиляторов, всех трёх процессов, двух профилей и двух областей измерения; medians≥1µs, robust CV≤0.10, нижняя граница CI>1 и полный набор корректности/санитайзеров. Точки с отдельным выигрышем не объявляются подтверждённой областью применения.

## 50 внешних исходников: исходная программа и отказ преобразования

Все 50 обычных translation units разобраны native AST. **200 исходных сборок**, все успешны; **198 запусков** завершились без ошибки, 2 ASan/UBSan-запуска одного файла выявили heap-buffer-overflow. Это не 198 численных проверок замены и не доказательство математической корректности исходных алгоритмов.

Для каждого файла выполнены GCC/Clang optimized и ASan+UBSan. Поданы upstream sample inputs или отдельные входы по исходным запросам, подключены исходные зависимости. Исходные main, функции и алгоритмы не исправлены. Отдельная доверенная обвязка перенаправляет stdin, настраивает расположение файлов и сохраняет stdout/stderr/созданные output.txt. Сборочные скрипты из репозиториев не запускались.

Первый отказ typed.v2/region.v1: 36 C++-файлов — preprocessor, 12 C-файлов — region_count (нет подходящего расписания циклов), 2 C-файла — signature. Полная MGS дополнительно даёт not_found на 14 C-файлах; leading-vectors/fixed-element отказывают по препроцессору на всех 50. Native-циклы не засчитаны как найденное поддерживаемое ядро. После первого прохода добавлена отдельная диагностика функций через native AST, без одобрения нового контекста и без построения планов: 83 функции с циклами, ни одна не совпала с принимаемым классом. Число диагностик по правилам/точностям не является числом исходников.

Диагностики второго прохода: {'loop_structure': 174, 'signature': 136, 'type': 12, 'layout': 2}. `signature` включает int main/возвращаемое значение и неподходящий набор параметров; `type/layout` — контейнеры, ссылки и T**; `loop_structure` — отсутствие нужного расписания явных for-циклов. Эти отказы не утверждают невозможность любой SIMD-векторизации.

В таблице «циклы» означает AST-инвентаризацию исходника, а не доказанное ядро. «—» означает, что кандидат не был разрешён и проверка/замер замены не выполнялись. Для каждого файла выбран побайтно исходный вариант.

| Источник, закреплённая версия | Язык / семейство | Циклы AST | Ядро найдено | Допустимо | Корректная замена | Ускорение | Отказ нового IR | Исходные запуски |
|---|---|---:|---|---|---|---|---|---|
| [learner_01: LinearRegression.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/CurveFittingMethods/LinearRegression/LinearRegression.cpp) | C++ / регрессия | 3 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_02: polynomial.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/CurveFittingMethods/PolynomialRegression/polynomial.cpp) | C++ / регрессия | 13 | нет | нет | — | — | preprocessor | 2/4 |
| [learner_03: trans.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/CurveFittingMethods/TranscendentalRegression/trans.cpp) | C++ / регрессия | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_04: RK4.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Differential%20Equation%20Solving/Runge-Kutta%204th%20Order%20Method/RK4.cpp) | C++ / ОДУ | 2 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_05: NewtonBackward.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/InterpolationMethods/NewtonBackward/NewtonBackward.cpp) | C++ / интерполяция | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_06: NewtonDividedDifference.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/InterpolationMethods/NewtonDividedDifference/NewtonDividedDifference.cpp) | C++ / интерполяция | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_07: NewtonForward.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/InterpolationMethods/NewtonForward/NewtonForward.cpp) | C++ / интерполяция | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_08: GaussElimination.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Linear%20Equation%20Solving/Gauss%20Elimination%20Method/GaussElimination.cpp) | C++ / линейные системы | 14 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_09: GaussJordan.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Linear%20Equation%20Solving/Gauss%20Jordan%20Elimination%20Method/GaussJordan.cpp) | C++ / линейные системы | 13 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_10: LU_Decomposition.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Linear%20Equation%20Solving/LU%20Decomposition%20Method/LU_Decomposition.cpp) | C++ / линейные системы | 19 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_11: Matrix_Inversion.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Linear%20Equation%20Solving/Matrix%20Inversion/Matrix_Inversion.cpp) | C++ / линейные системы | 17 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_12: Bisection.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Non-Linear%20Equation%20Solving/Bisection/Bisection.cpp) | C++ / поиск корней | 3 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_13: FalsePosition.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Non-Linear%20Equation%20Solving/False%20Position%28Regula%20Falsi%29/FalsePosition.cpp) | C++ / поиск корней | 5 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_14: NewtonRaphson.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Non-Linear%20Equation%20Solving/Newton%20Raphson/NewtonRaphson.cpp) | C++ / поиск корней | 7 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_15: Secant.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Non-Linear%20Equation%20Solving/Secant%20Method/Secant.cpp) | C++ / поиск корней | 4 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_16: Simpsons1-3rd.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Numerical%20Integration/Simpsons%201-3rd%20Rule/Simpsons1-3rd.cpp) | C++ / квадратура | 4 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_17: Simpsons3by8.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Numerical%20Integration/Simpsons%203by8%20Rule/Simpsons3by8.cpp) | C++ / квадратура | 4 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_18: DifferentiationBackward.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Numrical%20Differentiation/Differentiation%20by%20Backward%20Interpolation%20Method/DifferentiationBackward.cpp) | C++ / дифференцирование | 15 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_19: DifferentiationForward.cpp](https://github.com/TheAdnan-1/Numerical-Methods-Lab-GroupProject/blob/bb6b56207f85a79ebc0bc5ff031a56e0b1a5d747/src/Numrical%20Differentiation/Differentiation%20by%20Forward%20Interpolation%20Method/DifferentiationForward.cpp) | C++ / дифференцирование | 14 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_20: bisector-method.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/bisector-method.c) | C / поиск корней | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_21: curve-fitting-linear.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/curve-fitting-linear.c) | C / регрессия | 3 | нет | нет | — | — | signature | 4/4 |
| [learner_22: euler-improved.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/euler-improved.c) | C / ОДУ | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_23: euler-modified.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/euler-modified.c) | C / ОДУ | 2 | нет | нет | — | — | region_count | 4/4 |
| [learner_24: euler.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/euler.c) | C / ОДУ | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_25: lagrange-interpolation.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/lagrange-interpolation.c) | C / интерполяция | 4 | нет | нет | — | — | signature | 4/4 |
| [learner_26: newton-raphson.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/newton-raphson.c) | C / поиск корней | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_27: regula-falsi.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/regula-falsi.c) | C / поиск корней | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_28: runge-kutta-3rd-order.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/runge-kutta-3rd-order.c) | C / ОДУ | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_29: runge-kutta-4th-order.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/runge-kutta-4th-order.c) | C / ОДУ | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_30: secant.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/secant.c) | C / поиск корней | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_31: simpsons-one-third.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/simpsons-one-third.c) | C / квадратура | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_32: successive-approximation.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/successive-approximation.c) | C / поиск корней | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_33: trapezoidal.c](https://github.com/anupamsaikia/nmcp/blob/2f500b3ba682e18a24b24f1983e8f709d2b1e830/trapezoidal.c) | C / квадратура | 1 | нет | нет | — | — | region_count | 4/4 |
| [learner_34: gram_schmidt.cpp](https://github.com/TheAlgorithms/C-Plus-Plus/blob/b64d5ecd022e4eb6b7f3f9a1157f13eccbfa6b78/numerical_methods/gram_schmidt.cpp) | C++ / Gram–Schmidt/QR | 20 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_35: 05_gauss_elimination.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/05_gauss_elimination.cpp) | C++ / линейные системы | 9 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_36: 06_lu_decomposition.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/06_lu_decomposition.cpp) | C++ / линейные системы | 14 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_37: 07_jacobi.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/07_jacobi.cpp) | C++ / линейные системы | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_38: 08_gauss_seidel.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/08_gauss_seidel.cpp) | C++ / линейные системы | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_39: 18_rk4_ode.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/18_rk4_ode.cpp) | C++ / ОДУ | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_40: 19_eigen_power.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/19_eigen_power.cpp) | C++ / степенной метод | 8 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_41: 20_eigen_qr.cpp](https://github.com/twomathematicians-code/ccp_numerical_methods/blob/41551421d090936194b8cb972119387e46c854ea/src/20_eigen_qr.cpp) | C++ / Gram–Schmidt/QR | 16 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_42: L1_03_Horner's Rule.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / полиномиальная рекуррентность | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_43: L1_04_Bisection Method.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_44: L1_05_Fixed Point Method.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_45: L1_06_Newton-Raphson Method.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_46: L1_07_False position Method.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_47: L1_08_Secant Method.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 1 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_48: L1_09_Quotient Polynomial.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / полиномиальная рекуррентность | 3 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_49: L1_10_Find All Roots.cpp](https://gist.github.com/sorowar-cse/fb9564b3757796599d55369f9543afa2/ec2a8bc343896b365cd559a204ebd820da3c1169) | C++ / поиск корней | 3 | нет | нет | — | — | preprocessor | 4/4 |
| [learner_50: gramSchmidt.cpp](https://github.com/chrundle/gram-schmidt/blob/feb6043d31b0beed97bea759d04a1ce23329c14b/gramSchmidt.cpp) | C++ / Gram–Schmidt/QR | 22 | нет | нет | — | — | preprocessor | 4/4 |

## Структурные ограничения, а не подгонка под мелкие ошибки

1. **Жизненный цикл состояния.** В собственном контрольном фрагменте старый region.v1 принимал static-аккумулятор за локальный. Второй исходный коэффициент был 3, SIMD-кандидат получил 2. Текущее правило отклоняет persistent storage с `storage_duration`; это самостоятельный контрпример, не один из внешних 50. Общий AST-модуль также защищён от static-нормы MGS.

2. **Индекс и неизменяемое значение.** После оценки выявлен второй собственный контрпример: `dot=seed+(DATA_TYPE)j` принимался новым правилом, а быстрый путь обращался к отсутствующему j. Исходник компилировался на GCC/Clang, кандидат — нет. Теперь использование индукции как FP-значения отклоняется с `induction_value`; индексы памяти сохраняются. Для поддержки таких значений потребуется поэлементное построение значений полос, а не broadcast.

3. **Состояние между итерациями и снимки данных.** Внешние Jacobi и Gauss–Seidel похожи по арифметике, но один пишет x_new из старого x, другой немедленно обновляет x. На одинаковом входе первая итерация выводит [2.25,2.333333] и [2.25,1.583333]. Нужны явные версии памяти/зависимости; перенос текущего расписания на оба алгоритма без этого изменит поведение. Horner, ОДУ и итерационные корни также содержат переносимое между итерациями состояние.

4. **Границы функций и формы памяти.** В learner_50 dot/update вынесены в вызовы, данные представлены double** с отдельными столбцами; внутри helper dot есть ручная развёртка по 5. В learner_34 — std::array и возвращающие функции, в learner_41 — vector<vector<double>>. Требуются модели эффектов вызовов, непрямых видов памяти, их aliasing и порядка группирования. Предполагать непрерывное плоское размещение таких объектов нельзя.

5. **Несколько вычислений и окружающий I/O.** Регрессия содержит несколько связанных редукций, исключение Гаусса — деление на опорный элемент и row update без dot, квадратура — взвешенную редукцию. Численные блоки часто находятся в int main рядом с вводом/выводом. Ограниченная void-функция с одним ядром не покрывает этот класс; отдельное описание нескольких операций и анализ границ блока нужны до допуска.

6. **Наблюдаемый контракт и исходные дефекты.** learner_34 принимает B по значению: печатает рассчитанные векторы, но оставляет B вызывающего кода нулевым. Четыре отдельных неизменённых вызова подтвердили это; встроенные assert исходника работают с прежним нулевым B и не служат оракулом замены. stdout также является наблюдаемым результатом. learner_02 имеет выход за границу при печати коэффициентов на upstream input; исходник не исправлен и не может служить корректным численным эталоном на этом входе.

learner_44 и learner_41 выводят NaN на зафиксированных входах при успешном завершении. Это наблюдение базовой программы, а не ошибка кандидата. learner_31 выводит Inf из-за выбранного входа 0..1 для 1/x; отдельно добавленный вход 1..2 дал 0.693149 на обоих компиляторах/режимах. Этот дополнительный harness-вход учитывается отдельно, первоначальный вход/результат сохранён. Мелкие ошибки чужих исходников не исправлялись и не превращались в новые правила распознавания.

Практический следующий шаг по внешнему покрытию — один новый ограниченный класс: чистая редукция в возвращающей функции плюс проверяемое описание эффектов вызова. Затем отдельно память контейнеров/указателей и блок внутри int main. Этот вывод — интерпретация корпуса, а не уже реализованная поддержка.

## Изменения после оценки и воспроизводимость

До оценки зафиксированы 50 source/input SHA и commit/version URL; frozen rule включает 102 файла. Оценка не изменяла правила под внешние исходники. Native-диагностический драйвер добавлен после первого прохода; его результат не разрешает замены. Его первые технические попытки были прерваны из-за медленных повторных Path.resolve на Windows bind mount; итоговый проход завершился на всех 50 без ошибок. Права KILL добавлены только управляющему контейнеру для прекращения ограниченных дочерних процессов по тайм-ауту.

После итоговой численной/временной оценки правило **ужесточено** отказом induction_value. Исходный rule-freeze.json и результаты не переписаны; текущий rule-freeze-v2.json и архив pre-induction содержат old/new SHA и причину. Проверена идентичность планов и байтов всех 36 проверочных кандидатных контекстов и 36 сборочных контекстов таймера; повторное распознавание всех 50 дало те же отказы. Это повторная детерминированная проверка, **0 новых численных исполнений и 0 новых временных серий**. Приведённые исполнения относятся к первоначально испытанным байтам, которые текущий генератор выдаёт без изменений.

Более раннее изменение storage_duration также сделано после прежних GS/region оценок и явно отмечено в их отчётах. Архив pre-storage позволяет повторить старые результаты. Хеш известного релиза не является предикатом распознавания вычислений.

Артефакты:

- `eval/learner_numeric_corpus/{manifest.json,snapshots.json,rule-freeze.json,rule-freeze-v2.json,upstream/,inputs/}` — 50 закреплённых источников/входов и зависимости.
- `work/learner-corpus-20261002/` — все 50 JSON, stdout/stderr/output-файлы, побайтные selected originals, native/structural inventory и summary.
- `eval/typed_projection_coverage/` — собственные исходники, фиксированный набор и отдельный measurement protocol/freeze.
- `work/typed-projection-final-20261002.json` — 216 полных проверок/планы; `work/typed-measurements-20261002/` — сырые серии, кандидаты и выбранные оригиналы.
- `work/{storage-lifetime-counterexample,induction-invariance-counterexample,learner-observable-probes,typed-hardening-revalidation}-20261002.json` — отдельные контрпримеры и аудит.
- `eval/frozen_rules/{pre-storage-20261002,pre-induction-20261002}/` — исторические модули и записи изменений.

Воспроизведение внутри networkless benchmark-runner с read-only Backend/eval/examples и отдельным /results; процессы компиляции/исполнения uid/gid 10002, лимиты времени/памяти, no-new-privileges. При необходимости тайм-аута родительскому контейнеру нужен CAP_KILL; исполняемый исходник полномочий не получает.

- Текущие полные численные проверки: `python -m eval.check_current_typed_projection`.
- Текущий аудит байтов/отказов: `python -m eval.revalidate_typed_hardening`, исходный work mount на `/evidence:ro`.
- Исторический внешний проход: `python -m eval.evaluate_learner_corpus --output /results`; сначала overlay archived pre-induction typed module для initial freeze.
- Исторические замеры: `python -m eval.measure_typed_projection --proof /evidence/typed-projection-final-20261002.json`; тот же overlay.
- Отчёт: `py -3 -m eval.summarize_typed_learner_corpus`.

Итоговые Linux-регрессии: **198 passed**. Отдельная попытка в Windows дала 48 passed/1 parse_failed для PolyBench из-за отсутствующего системного C-контекста; соответствующий тест и все остальные прошли в Linux. Это ограничение host toolchain, не изменение допусков.

Подробные границы принимаемого класса и оценка переиспользования для применения Хаусхолдера: [TYPED_PROJECTION_SUPPORTED_CLASS.md](TYPED_PROJECTION_SUPPORTED_CLASS.md). Полная реализация Хаусхолдера сюда не добавлялась.
