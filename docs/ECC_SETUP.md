# ECC для ISAC

Установлен компактный локальный вариант Everything Claude Code:
`ecc-isac@isac-local`, версия `2.2.3-isac.2`.

Исходник: https://github.com/affaan-m/ECC, релиз `v2.2.3`, коммит
`c05b2d6614f62f6db0047669aa4eefb223d478f9`, лицензия MIT.

## Состав

Восемь навыков ECC: `python-patterns`, `python-testing`, `cpp-coding-standards`,
`cpp-testing`, `docker-patterns`, `api-design`, `security-review`, `tdd-workflow`.
Навык TDD адаптирован под ISAC; исходная инструкция сохранена как справочный файл.

Два локальных навыка: `isac-verification` и `isac-team`.

Три агента в `.codex/agents/`: `isac_explorer`, `isac_developer`, `isac_reviewer`.
Модель и уровень рассуждения наследуются от текущего Codex. Исследователь и
ревьюер работают в режиме чтения; разработчик запрашивает `workspace-write`.
Фактические разрешения определяются текущей политикой Codex.

Навыки автоматически выбираются по задаче. Примеры явного вызова:

```text
Используй $isac-team для реализации этой функции в ISAC.
Используй $isac-verification для проверки текущих изменений.
```

## Проверка и повторная установка

Из корня ISAC:

```powershell
codex plugin marketplace add .\tools\ecc-isac
codex plugin add ecc-isac@isac-local
codex plugin list --json
```

Пакет содержит только выбранные навыки. В его манифесте нет хуков или MCP-серверов.
Для браузера используются уже доступные инструменты Codex. Это локальная
адаптация ECC, а не полная установка официального `ecc@ecc`.

Плагин доступен с нового хода/сеанса Codex; при необходимости перезапустить
приложение. Агенты проекта подхватываются при открытии ISAC в новом сеансе.

## Ruff и проверка навыков

Зависимости из `requirements-dev.txt` и Ruff установлены в отдельное окружение
`tools/ecc-checks/.venv`, вне окружения приложения. Дополнительная версия Ruff
записана в `tools/ecc-checks/requirements.txt`.

```powershell
& '.\tools\ecc-checks\.venv\Scripts\ruff.exe' check --ignore N999 Backend/affected_file.py
& '.\tools\ecc-checks\.venv\Scripts\python.exe' -m pytest tests/test_affected_module.py -q -p no:cacheprovider
docker compose config --quiet
```

`N999` исключён явно: существующее имя пакета `Backend` не соответствует
требованию Ruff к строчному имени модуля. Исходники и `pyproject.toml` не менялись.

Пути к изменённым файлам и тестам выбираются по задаче. Инструкция
`isac-verification` описывает проверки AST, численной корректности и стенда.
Порог покрытия 80% из общих примеров ECC не добавлен в требования ISAC.

После изменения локального пакета повторить `codex plugin add ecc-isac@isac-local`,
затем проверить файлы в установленном кэше. Исходники пакета остаются в
`tools/ecc-isac`; оригинальная лицензия — `tools/ecc-isac/LICENSE`.

## Результат установки 13 октября 2026 года

Codex подтвердил установку и включение `ecc-isac@isac-local`. Проверены десять
навыков, хэши четырнадцати файлов ресурсов в кэше и конфигурации трёх агентов.
Проект доверенный; модель `gpt-6.1-sol` и уровень `xhigh` сохранены.

Контрольный тест
`tests/test_numeric_kernel_patterns.py::test_scope_excludes_unreachable_helpers_and_keeps_recursive_closure`
прошёл в отдельном окружении: `1 passed`. Проверка Ruff для `Backend/__init__.py`
с указанным выше исключением `N999`, `docker compose config --quiet` и
`pip check` также прошли. Это проверка установки и доступности инструментов;
полный набор регрессий и live-бенчмарки не запускались.
