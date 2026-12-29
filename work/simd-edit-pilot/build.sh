set -eu
cd "$1"
export LC_ALL=C
flags="-O3 -gline-tables-only -mavx2 -std=c++17 -ffp-contract=off -I."
cp Simd/SimdBaseAbsDifferenceSum.cpp baseline.cpp
python - <<'PY'
from pathlib import Path
p = Path("baseline.cpp").read_text()
decl = "        int PixelDifference(int a, int b);\n"
p = p.replace("        void AbsDifferenceSum(", decl + "        void AbsDifferenceSum(", 1)
p = p.replace("rowSum += AbsDifferenceU8(a[col], b[col]);",
              "rowSum += PixelDifference(a[col], b[col]);", 1)
Path("edited.cpp").write_text(p)
PY
cat > helper.cpp <<'EOF'
#include "Simd/SimdMath.h"
namespace Simd { namespace Base {
int PixelDifference(int a, int b) { return AbsDifferenceU8(a, b); }
}}
EOF
diff -u baseline.cpp edited.cpp > diff.txt || test "$?" -eq 1
cat helper.cpp >> diff.txt
clang++ --version
for variant in baseline edited; do
    clang++ $flags -S -emit-llvm "$variant.cpp" -o "$variant.ll"
    clang++ $flags -Rpass=loop-vectorize -Rpass-missed=loop-vectorize -c "$variant.cpp" -o "$variant.o" 2>"$variant.remarks"
    symbol=$(nm "$variant.o" | awk '/16AbsDifferenceSumE/ {print $3; exit}')
    test -n "$symbol"
    objdump -drC --disassemble="$(c++filt "$symbol")" "$variant.o" > "$variant.asm"
    clang++ $flags "$variant.o" helper.cpp check.cpp -o "$variant.check"
    echo "$variant"
    "./$variant.check"
done
