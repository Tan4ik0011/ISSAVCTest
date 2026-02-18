import os
import sys
from models import JsonRepository
from Backend.engine import AnalyzerEngine

if sys.platform == "win32":
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')


def main():
    source_file = "test_matrix.cpp"
    if not os.path.exists(source_file):
        print(f"Файл {source_file} не найден.")
        return

    issues, fixed, diff = AnalyzerEngine(JsonRepository()).analyze(source_file)

    print(f"\n=== АНАЛИЗ: {source_file} ===")
    for i in issues:
        print(f"Стр {i.line} [{i.category_id}] | {i.title}")

    print("\n=== ИСПРАВЛЕНИЯ ===")
    print(diff if diff else "Нет изменений")

    print("\n=== ИТОГОВЫЙ КОД ===")
    print(fixed)


if __name__ == "__main__":
    main()