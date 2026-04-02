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

Важно: эти tools намеренно закреплены только за iOS-проектом `APIClient` и не работают по `rag` или `mcp-demo`.

## Запуск через uv

```bash
cd /Users/pinprick/Documents/projects/AIChallenge/mcp-demo
uv venv
uv sync
uv run python server.py --host 127.0.0.1 --port 8000 --name mcp-server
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

## Проверка через Python

```bash
cd /Users/pinprick/Documents/projects/AIChallenge/mcp-demo
uv run python - <<'PY'
from server import current_git_branch, list_project_files, git_diff_summary, git_changed_files, git_diff

print(current_git_branch())
print(list_project_files(limit=5))
print(git_diff_summary(max_lines=10))
print(git_changed_files(limit=10))
print(git_diff(max_chars=1000))
PY
```

## Где интегрируется в iOS-приложении

- transport client: `APIClient/APIClient/MCPService.swift`
- orchestrator: `APIClient/APIClient/MCPOrchestration.swift`
- agent tool loop: `APIClient/APIClient/ChatAgent.swift`
