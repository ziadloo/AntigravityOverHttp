# Antigravity Over HTTP 🚀

An HTTP gateway and developer dashboard for executing Google's Antigravity AI agents via webhooks and API triggers. Define endpoint patterns, map incoming HTTP request details (headers, queries, JSON bodies) using Jinja2 prompts, and execute agents synchronously or in the background.

---

## Features

- **Dynamic Route Matching**: Supports matching patterns like `/status/{service}` or `/webhooks/:source` and extracts path parameters automatically.
- **Rich Jinja2 Context**: Injects `headers`, `query_params`, `query_string`, `body`, `json` (parsed), and `path_params` directly into your prompt templates.
- **Developer Dashboard**: High-fidelity dark mode interface to view executions log history, duration metrics, agent thoughts/reasoning, and final outputs.
- **Hot-Reload Config Editor**: Modify your `config.yaml` rules directly in the browser. Saving instantly compiles and applies updates without restarting the server.
- **Simulated Endpoint Tester**: Trigger and debug requests directly from the dashboard to preview agent behavior.
- **Flexible Execution Modes**: Run agents synchronously (`sync` returns text response) or asynchronously (`background` launches tasks and returns a tracking `run_id`).

---

## Directory Structure

- `server.py`: FastAPI server handling dynamic routing, Jinja2 rendering, and the dashboard API.
- `database.py`: SQLite logging database (`runs.db`) storing request history and agent execution details.
- `config.yaml`: Configuration file for routing patterns and agent specifications.
- `templates/dashboard.html`: The glassmorphic web dashboard interface.
- `requirements.txt`: Python package dependencies list.

---

## Getting Started

### 1. Install Dependencies

Install the required Python modules. (Ensure you have Google's `antigravity` SDK installed as well):

```bash
pip install -r requirements.txt
```

### 2. Configure Credentials

Depending on the `backend` option specified in `config.yaml`, authentication is handled differently:

#### Option A: CLI Backend (`backend: cli` - Default / Recommended)
This mode executes requests by invoking your local pre-authenticated `agy` CLI binary. 
- **API Key Required**: No.
- **Setup**: Simply ensure that you are logged into Antigravity in your terminal (run `agy` and complete authentication if not already done). The server will inherit your ambient keyring/OAuth authorization.

#### Option B: SDK Backend (`backend: sdk`)
This mode uses the `google.antigravity` Python SDK library. It requires a Gemini API key.
1. **Environment Variable**: Set it in your shell:
   ```bash
   export GEMINI_API_KEY="your-api-key-here"
   ```
2. **Configuration File**: Specify it at the top level of `config.yaml` (or per endpoint):
   ```yaml
   api_key: "your-api-key-here"
   ```


### 3. Run the Server

Start the FastAPI application. By default, it will load the local `config.yaml`:

```bash
python3 server.py
```

You can optionally specify a custom configuration file as a command-line argument using `--config` (or `-c`):

```bash
python3 server.py --config my_custom_config.yaml
```

The server will start on `http://localhost:8000`. 

---

## Using the Dashboard

Open `http://localhost:8000` in your web browser. You'll see:

1. **Executions Log**: A complete history of all incoming requests, execution speeds, status badges (Running, Success, Failed), and collapsible inspector panels showing:
   - Request Headers and Body
   - Fully rendered prompt sent to the AI agent
   - Intermediate agent thoughts and tool calls
   - Final agent output text
2. **Endpoints Config**: A live configuration editor. You can copy/paste or edit endpoint routes and click **Save & Hot-Reload** to apply modifications instantly.
3. **Endpoint Tester**: A visual REST client. Input paths, select methods, add custom headers/body parameters, and simulate requests to test prompt rendering and agent responses immediately.

---

## Configuration Schema (`config.yaml`)

Define your API mapping rule list under the `endpoints` array:

```yaml
# Server host and port to bind to
server:
  host: "0.0.0.0"
  port: 8000

# Execution backend:
# - "cli": Uses the local, pre-authenticated 'agy' CLI binary (recommended, no API key required).
# - "sdk": Uses google.antigravity Python SDK (requires a Gemini API key).
backend: cli

# Global API Key (Optional, only used if backend is "sdk"). If empty, the GEMINI_API_KEY environment variable is used.
api_key: ""



endpoints:
  - method: POST
    path: /webhooks/example
    mode: sync # "sync" or "background"
    model: gemini-2.5-flash
    prompt: |
      You are an automated triage assistant.
      An HTTP webhook was received.
      JSON Body: {{ json | tojson(indent=2) }}
      Headers: {{ headers | tojson(indent=2) }}
      
      Provide a 1-sentence description of this event.

  - method: GET
    path: /greet/{name}
    mode: sync
    model: gemini-2.5-flash
    prompt: |
      Construct a creative greeting for user: {{ path_params.name }}.
      URL query parameters: {{ query_params }}
      
  - method: POST
    path: /tasks/run
    mode: background # returns immediately with { "run_id": "..." }
    model: gemini-2.5-flash
    prompt: |
      Run the following instruction:
      {{ body }}
    capabilities:
      enable_subagents: true
      enabled_tools:
        - run_command
        - edit_file
        - finish
```

### Template Placeholders Available:

| Variable | Type | Description |
| :--- | :--- | :--- |
| `{{ json }}` | Object / Dict | Decoded JSON payload if request Content-Type is `application/json`. |
| `{{ query_params }}` | Dict | Query parameters parsed from the request URL. |
| `{{ query_string }}` | String | Raw URL query string. |
| `{{ path_params }}` | Dict | Matched variables from curly braces (e.g. `{name}`) or colons (e.g. `:name`). |
| `{{ headers }}` | Dict | Incoming request headers (keys are normalized to lowercase). |
| `{{ body }}` | String | Raw unparsed body text. |
| `{{ method }}` | String | HTTP method (e.g. `GET`, `POST`). |
| `{{ path }}` | String | Path portion of the request URL. |

---

## Execution Modes

### 1. Synchronous Mode (`mode: sync`)
The server forwards the request, waits for the Antigravity agent to complete execution, and returns the agent's output as plain text (`text/plain`) in the HTTP response.
* **Tip**: If you pass the query parameter `?format=json` to a synchronous endpoint, the server will return a structured JSON response containing the status, run ID, thoughts, and output.

### 2. Asynchronous Mode (`mode: background`)
For longer-running tasks (like file editing or commands), use `background` mode. The server logs the request, starts the agent execution in a separate background thread, and immediately returns a `202 Accepted` response:
```json
{
  "status": "RUNNING",
  "run_id": "run_94101ebdfbf9",
  "message": "Agent execution initiated in background.",
  "dashboard_url": "/dashboard?run_id=run_94101ebdfbf9"
}
```
You can monitor progress, intermediate thoughts, and final outputs in real-time on the Dashboard.
