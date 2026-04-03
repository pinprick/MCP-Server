# MCP Demo Server

`mcp-demo/` — это Python MCP server на `FastMCP`, который приложение использует как источник tools.

## Что здесь есть

- demo-tools для поиска/суммаризации/сохранения в файл
- scheduler/weather tools
- project-context tools для iOS-проекта `APIClient`
- fake CRM tools для support demo на локальных JSON-файлах

## Fake CRM tools

Локальные demo-данные лежат в:

- `mcp-demo/mock_data/users.json`
- `mcp-demo/mock_data/tickets.json`

Сейчас доступны:

- `get_user_by_id`
- `get_ticket_by_id`
- `get_support_context`

`get_support_context` возвращает агрегированный ответ:

- `user`
- `ticket`
- `consistency.ticketMatchesUser`
- `warnings`

Это нужно для demo-сценария “Ассистент поддержки пользователей” в iOS-приложении.

## Project-context tools

Сейчас доступны:

- `current_git_branch`
  Возвращает текущую git-ветку проекта `APIClient`.
- `list_project_files`
  Возвращает список tracked-файлов репозитория `APIClient`.
- `git_diff_summary`
  Возвращает краткий `git status --short` и `git diff --stat` для `APIClient`.
- `git_changed_files`
  Возвращает список изменённых и untracked файлов с git-статусами.
- `git_diff`
  Возвращает текущий diff относительно `HEAD` для tracked changes и список untracked файлов.
- `read_project_file`
  Читает текстовый файл из pinned-репозитория `APIClient`.

## File tools

Новые file-oriented tools работают внутри настроенного `project root` и не выходят за его пределы:

- `list_files`
  Возвращает список файлов внутри project root.
  Поддерживает:
  - `path`
  - `recursive`
  - `extensions`
  - `include_patterns`
  - `exclude_patterns`
- `read_file`
  Читает текстовый файл по относительному пути внутри project root.
- `search_in_files`
  Ищет строку по нескольким файлам и возвращает:
  - `path`
  - `line`
  - `snippet`
  - `matchKind`
- `generate_diff`
  Строит unified diff для нового содержимого файла, не записывая его на диск.
- `write_file`
  Создаёт или перезаписывает файл и возвращает:
  - `changeType`
  - `changed`
  - `bytesWritten`
  - `diff`

Ограничения и защита:

- все пути валидируются относительно `project root`
- выход за пределы root запрещён
- бинарные файлы не поддерживаются
- по умолчанию игнорируются директории:
  - `.git`
  - `build`
  - `DerivedData`
  - `.deriveddata`
  - `.build`
  - `Pods`
  - `index`
  - `outputs`
  - `node_modules`
  - `__pycache__`
  - `.venv`

Важно: git/project-context tools по-прежнему рассчитаны на git-репозиторий проекта, а file tools используют тот же безопасный `project root`.

## Запуск через uv

```bash
cd /Users/pinprick/Documents/projects/AIChallenge/mcp-demo
uv venv
uv sync
uv run python server.py --host 127.0.0.1 --port 8000 --name mcp-server
```

Если нужно протестировать file tools на другом локальном проекте:

```bash
uv run python server.py \
  --host 127.0.0.1 \
  --port 8000 \
  --name mcp-server \
  --project-root /absolute/path/to/project
```

После запуска endpoint MCP:

```text
http://127.0.0.1:8000/mcp
```

## Проверка через curl

Сначала выполните `initialize`, получите `Mcp-Session-Id`, затем:

- `tools/list`
- `tools/call` для `current_git_branch`
- `tools/call` для `list_project_files`
- `tools/call` для `git_diff_summary`
- `tools/call` для `git_changed_files`
- `tools/call` для `git_diff`
- `tools/call` для `read_project_file`
- `tools/call` для `list_files`
- `tools/call` для `read_file`
- `tools/call` для `search_in_files`
- `tools/call` для `generate_diff`
- `tools/call` для `write_file`

## Проверка через Python

```bash
cd /Users/pinprick/Documents/projects/AIChallenge/mcp-demo
uv run python - <<'PY'
from server import current_git_branch, list_project_files, git_diff_summary, git_changed_files, git_diff, list_files, search_in_files

print(current_git_branch())
print(list_project_files(limit=5))
print(git_diff_summary(max_lines=10))
print(git_changed_files(limit=10))
print(git_diff(max_chars=1000))
print(list_files(path="APIClient", extensions=[".swift"], recursive=False, limit=5))
print(search_in_files(query="URLSession", path="APIClient", extensions=[".swift"], max_results=5))
PY
```

## Где интегрируется в iOS-приложении

- transport client: `APIClient/APIClient/MCPService.swift`
- orchestrator: `APIClient/APIClient/MCPOrchestration.swift`
- agent tool loop: `APIClient/APIClient/ChatAgent.swift`
