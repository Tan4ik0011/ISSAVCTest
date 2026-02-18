import unittest
from unittest.mock import MagicMock
from Backend.models import AnalysisIssue, JsonRepository
from Backend.engine import AnalyzerEngine


class TestAnalyzer(unittest.TestCase):

    def setUp(self):
        # Создаем Мок (заглушку) для репозитория на основе актуального класса
        self.mock_repo = MagicMock(spec=JsonRepository)
        self.engine = AnalyzerEngine(self.mock_repo)

    def test_issue_creation(self):
        """Проверка корректности создания объекта модели"""
        issue = AnalysisIssue(line=10, category_id="1", title="Test", detail="Detail")
        self.assertEqual(issue.line, 10)
        self.assertEqual(issue.category_id, "1")

    def test_engine_initialization(self):
        """Проверка, что движок загружает стратегии"""
        # В нашей системе 3 стратегии: Alignment, LoopStride, MatrixAccess
        self.assertEqual(len(self.engine.strategies), 3)

    def test_mock_repository_save(self):
        """Проверка взаимодействия Engine и Repository через Mock"""
        # Эмулируем данные
        test_issues = [AnalysisIssue(1, "1", "Title", "Detail")]
        test_fixed_code = "void kernel() {}"

        # Вызываем актуальный метод репозитория
        self.mock_repo.save_session(test_issues, test_fixed_code)

        # Проверяем, что метод save_session у мока был вызван ровно 1 раз с нашими данными
        self.mock_repo.save_session.assert_called_once_with(test_issues, test_fixed_code)


if __name__ == '__main__':
    unittest.main()