import json
from dataclasses import dataclass, asdict
from typing import List, Optional

@dataclass
class HPCMetric:
    name: str
    value: str
    description: str
    line: int
    context: str

@dataclass
class AnalysisIssue:
    line: int
    category_id: str
    title: str
    detail: str
    severity: str  # "LOW", "MEDIUM", "HIGH", "CRITICAL"
    recommendation: Optional[str] = None
    extra_info: Optional[str] = None
    fix_type: Optional[str] = None

class JsonRepository:
    def save_session(self, issues: List[AnalysisIssue], metrics: List[HPCMetric], fixed_code: str):
        """Сохранение результатов анализа в JSON файл"""
        data = {
            "metrics": [asdict(m) for m in metrics],
            "issues": [asdict(i) for i in issues],
            "final_code": fixed_code
        }
        with open("result_metrics.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)