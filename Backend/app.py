from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import os
import traceback

# Импортируем из новых раздельных файлов
from analyzer import AnalyzerEngine
from benchmarker import BenchmarkEngine
from models import JsonRepository

app = FastAPI(title="HPC Analyzer API")

# Настройка CORS, чтобы фронтенд мог обращаться к бэкенду
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"]
)


class CodeRequest(BaseModel):
    code: str


class BenchmarkRequest(BaseModel):
    original_code: str
    optimized_code: str


@app.post("/analyze")
async def analyze_code(request: CodeRequest):
    temp_file = "temp_code.cpp"
    # Сохраняем код во временный файл для анализа Clang
    with open(temp_file, "w", encoding="utf-8-sig") as f:
        f.write(request.code)
    try:
        # AnalyzerEngine теперь импортируется из analyzer.py
        issues, metrics, fixed, diff = AnalyzerEngine(JsonRepository()).analyze(temp_file)

        return {
            "issues": [i.__dict__ for i in issues],
            "metrics": [m.__dict__ for m in metrics],
            "fixed_code": fixed,
            "diff": diff
        }
    except Exception as e:
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        # Очистка временного файла
        if os.path.exists(temp_file):
            os.remove(temp_file)


@app.post("/benchmark")
async def run_benchmark(request: BenchmarkRequest):
    try:
        # BenchmarkEngine теперь импортируется из benchmarker.py
        bench = BenchmarkEngine()
        result = bench.run(request.original_code, request.optimized_code)
        return result
    except Exception as e:
        print(traceback.format_exc())
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    import uvicorn

    # Запуск сервера на порту 8000
    uvicorn.run(app, host="0.0.0.0", port=8000)