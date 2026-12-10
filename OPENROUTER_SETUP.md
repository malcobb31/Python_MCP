# OpenRouter setup for Python_MCP

This patch replaces Gemini with OpenRouter's OpenAI-compatible Chat Completions API.
The MCP server remains a local stdio child process.

## Files

- `harness.py` — full OpenRouter-enabled harness, preserving the focus monitor and benchmark result fields.
- `openrouter_adapter.py` — OpenRouter request loop and MCP tool-schema/result conversion.
- `bench.py` — benchmark runner with `openrouter/free` as its default model and `OPENROUTER_API_KEY` preflight.
- `requirements-openrouter.txt` — required OpenAI-compatible Python client dependency.

## Install

Run from the macOS project root, using the project's existing virtual environment:

```bash
.venv/bin/python -m pip install -r requirements-openrouter.txt
```

Or install the dependency directly:

```bash
.venv/bin/python -m pip install --upgrade openai
```

## Set the API key

Create a key at https://openrouter.ai/keys. Then set it without typing the secret into shell history:

```bash
read -s "OPENROUTER_API_KEY?Paste your OpenRouter API key: "
export OPENROUTER_API_KEY
printf '\n'
```

Do not set `GEMINI_API_KEY`; this version does not use it.

## Smoke test

```bash
.venv/bin/python - <<'PY'
import os
from openai import OpenAI

client = OpenAI(
    api_key=os.environ["OPENROUTER_API_KEY"],
    base_url="https://openrouter.ai/api/v1",
)
response = client.chat.completions.create(
    model="openrouter/free",
    messages=[{
        "role": "user",
        "content": "Call probe with ok=true. Do not answer normally.",
    }],
    tools=[{
        "type": "function",
        "function": {
            "name": "probe",
            "description": "A tool-calling smoke test.",
            "parameters": {
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
            },
        },
    }],
    tool_choice="auto",
    parallel_tool_calls=False,
)
message = response.choices[0].message
print("Model:", response.model)
if not message.tool_calls:
    raise SystemExit("FAILED: selected model did not return a function call")
print("Tool:", message.tool_calls[0].function.name)
print("Arguments:", message.tool_calls[0].function.arguments)
PY
```

The smoke test only verifies a basic completion. The benchmark also needs a model that can call tools; `openrouter/free` is OpenRouter's free-model router and can route tool-enabled requests to compatible free models.

## Run one scenario first

```bash
LOG_FILE="openrouter_test_$(date +%Y%m%d_%H%M%S).log"
nohup .venv/bin/python -u bench.py \
  --task 1 --n 1 --timeout 120 --model openrouter/free \
  > "$LOG_FILE" 2>&1 < /dev/null &

echo $! > benchmark.pid
printf 'PID: %s\nLog: %s\n' "$(cat benchmark.pid)" "$LOG_FILE"
```

Watch the log:

```bash
tail -f "$LOG_FILE"
```

After the test succeeds, run the remaining tasks:

```bash
LOG_FILE="openrouter_all_$(date +%Y%m%d_%H%M%S).log"
nohup .venv/bin/python -u bench.py \
  --task all --n 3 --timeout 120 --model openrouter/free \
  > "$LOG_FILE" 2>&1 < /dev/null &

echo $! > benchmark.pid
printf 'PID: %s\nLog: %s\n' "$(cat benchmark.pid)" "$LOG_FILE"
```

## Notes

- `--model` can override the router, but use a free model ID that supports tools if you want to stay within the free model allowance.
- OpenRouter's current standard free-model allowance is 20 requests/minute and 50 requests/day for free variants. It can rise to 1,000 requests/day after at least $10 in lifetime credits purchases. Failed attempts count toward the daily allowance. A benchmark run can make multiple model requests for each task, so 24 task repetitions can exhaust the daily allowance. Start with one task and one repetition.
- `steps` in the returned harness result counts dispatched MCP tool calls. `model_requests` counts API requests separately.
- The adapter disables parallel tool calls and dispatches at most one tool per model response, preserving snapshot-scoped Accessibility IDs.
- The earlier `AXValueRef` object has no attribute `x` error is in the Python Accessibility observer/server source, not in these provider files. That source was not included in the uploaded files and must be patched separately before the benchmark can pass.
