from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from engine import AnalyzerEngine, BenchmarkEngine
from models import JsonRepository
import os
import traceback

app = FastAPI(title="HPC Analyzer API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class CodeRequest(BaseModel):
    code: str


class BenchmarkRequest(BaseModel):
    original_code: str
    optimized_code: str


@app.post("/analyze")
async def analyze_code(request: CodeRequest):
    temp_file = "temp_code.cpp"
    with open(temp_file, "w", encoding="utf-8-sig") as f:
        f.write(request.code)
    try:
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
        if os.path.exists(temp_file):
            os.remove(temp_file)


@app.post("/benchmark")
async def run_benchmark(request: BenchmarkRequest):
    try:
        bench = BenchmarkEngine()
        result = bench.run(request.original_code, request.optimized_code)
        return result
    except Exception as e:
        print(traceback.format_exc())
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)