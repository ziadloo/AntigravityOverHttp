import os
import re
import sys
import time
import uuid
import yaml
import inspect
import asyncio
import argparse
from typing import Optional, List, Dict, Any
from urllib.parse import urlparse, parse_qs

# Parse custom command line arguments. We use parse_known_args() so uvicorn's hot-reload arguments do not cause errors.
parser = argparse.ArgumentParser(description="Antigravity over HTTP Gateway")
parser.add_argument(
    "--config", "-c",
    type=str,
    default="config.yaml",
    help="Path to the YAML configuration file (default: config.yaml)"
)
args, _ = parser.parse_known_args()
CONFIG_FILEPATH = args.config

from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

# Import database layer
from database import Database, init_db

# Import Antigravity SDK
try:
    from google.antigravity import Agent, LocalAgentConfig, CapabilitiesConfig
    from google.antigravity.types import BuiltinTools
except ImportError as e:
    print(f"Error importing google.antigravity: {e}")
    sys.exit(1)

# Helper to compile path patterns into regex for dynamic matching
def compile_path_pattern(path_pattern: str):
    # Normalize: start with / and remove trailing / (except for root)
    if not path_pattern.startswith('/'):
        path_pattern = '/' + path_pattern
    if path_pattern != '/' and path_pattern.endswith('/'):
        path_pattern = path_pattern.rstrip('/')
        
    parts = []
    last_idx = 0
    # Match both {param_name} and :param_name syntax
    pattern = re.compile(r'\{([a-zA-Z0-9_]+)\}|(?<=/):([a-zA-Z0-9_]+)')
    for match in pattern.finditer(path_pattern):
        # Add escaped static segment
        static_part = path_pattern[last_idx:match.start()]
        parts.append(re.escape(static_part))
        
        # Add capturing group for parameter
        param_name = match.group(1) or match.group(2)
        parts.append(f"(?P<{param_name}>[^/]+)")
        last_idx = match.end()
        
    # Add remaining static segment
    parts.append(re.escape(path_pattern[last_idx:]))
    final_regex_str = '^' + ''.join(parts) + '$'
    return re.compile(final_regex_str)

# Helper to render prompt templates using Jinja2
def render_prompt(template_str: str, context: dict) -> str:
    from jinja2 import Template
    template = Template(template_str)
    return template.render(**context)

# Class to manage configuration hot-reloading
class ConfigManager:
    def __init__(self, filepath="config.yaml"):
        self.filepath = filepath
        self.last_mtime = 0
        self.config = {}
        self.compiled_endpoints = []
        self.load_config()
        
    def load_config(self):
        try:
            if not os.path.exists(self.filepath):
                # Save an empty shell if not exists
                with open(self.filepath, "w") as f:
                    yaml.dump({"endpoints": []}, f)
                    
            mtime = os.path.getmtime(self.filepath)
            if mtime > self.last_mtime:
                with open(self.filepath, "r") as f:
                    self.config = yaml.safe_load(f) or {}
                self.last_mtime = mtime
                self.compile_endpoints()
                print(f"[{time.strftime('%H:%M:%S')}] Config loaded. Found {len(self.compiled_endpoints)} endpoints.")
        except Exception as e:
            print(f"Error loading configuration: {e}")
            
    def compile_endpoints(self):
        self.compiled_endpoints = []
        endpoints_list = self.config.get("endpoints", []) or []
        for ep in endpoints_list:
            method = ep.get("method", "GET").upper()
            path = ep.get("path", "")
            if not path:
                continue
            
            # Normalize path
            if not path.startswith('/'):
                path = '/' + path
            
            compiled_regex = compile_path_pattern(path)
            self.compiled_endpoints.append({
                "method": method,
                "path_pattern": path,
                "regex": compiled_regex,
                "prompt": ep.get("prompt", ""),
                "model": ep.get("model"),
                "mode": ep.get("mode", "sync"),
                "system_instructions": ep.get("system_instructions"),
                "capabilities": ep.get("capabilities"),
                "api_key": ep.get("api_key") or self.config.get("api_key"),
                "backend": ep.get("backend") or self.config.get("backend", "sdk")
            })
            
    def match_request(self, method: str, path: str):
        self.load_config()
        # Normalize path
        if path != '/' and path.endswith('/'):
            path = path.rstrip('/')
            
        for ep in self.compiled_endpoints:
            if ep["method"] == method:
                match = ep["regex"].match(path)
                if match:
                    return ep, match.groupdict()
        return None, {}

# Instantiate global config manager
config_manager = ConfigManager(filepath=CONFIG_FILEPATH)

# Background task executor for Antigravity Agent runs
async def run_agent_task(
    run_id: str,
    prompt: str,
    model_name: Optional[str] = None,
    api_key: Optional[str] = None,
    system_instructions: Optional[str] = None,
    capabilities_dict: Optional[dict] = None,
    backend: str = "sdk"
):
    start_time = time.time()

    if backend == "cli":
        # Execute using agy CLI!
        cmd = ["agy"]
        
        # Read custom CLI arguments from configuration
        cli_args = config_manager.config.get("cli_args", [])
        if isinstance(cli_args, list):
            for arg in cli_args:
                if arg:
                    cmd.append(str(arg))
                    
        if model_name:
            cmd.extend(["--model", model_name])
        cmd.extend(["--print", prompt])
        
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=os.getcwd()
            )
            stdout_bytes, stderr_bytes = await process.communicate()
            execution_time = time.time() - start_time
            
            stdout_str = stdout_bytes.decode("utf-8")
            stderr_str = stderr_bytes.decode("utf-8")
            
            if process.returncode == 0:
                await Database.update_run(
                    run_id=run_id,
                    status="SUCCESS",
                    response=stdout_str,
                    thoughts="Executed via agy CLI backend using ambient user authentication.",
                    execution_time=execution_time
                )
                return True, stdout_str, "Executed via agy CLI backend using ambient user authentication.", ""
            else:
                err_msg = f"CLI Execution failed with return code {process.returncode}.\nStderr:\n{stderr_str}"
                await Database.update_run(
                    run_id=run_id,
                    status="FAILED",
                    error=err_msg,
                    execution_time=execution_time
                )
                return False, "", "", err_msg
        except Exception as e:
            err_msg = f"Failed to start agy CLI process: {e}"
            await Database.update_run(
                run_id=run_id,
                status="FAILED",
                error=err_msg,
                execution_time=time.time() - start_time
            )
            return False, "", "", err_msg
    
    # Process Capabilities
    capabilities = None
    if capabilities_dict:
        try:
            enable_subagents = capabilities_dict.get("enable_subagents", True)
            enabled_tools_list = capabilities_dict.get("enabled_tools")
            disabled_tools_list = capabilities_dict.get("disabled_tools")
            
            enabled_tools = None
            if enabled_tools_list is not None:
                enabled_tools = []
                for t in enabled_tools_list:
                    for enum_val in BuiltinTools:
                        if enum_val.value == t or enum_val.name.lower() == t.lower():
                            enabled_tools.append(enum_val)
                            break
                            
            disabled_tools = None
            if disabled_tools_list is not None:
                disabled_tools = []
                for t in disabled_tools_list:
                    for enum_val in BuiltinTools:
                        if enum_val.value == t or enum_val.name.lower() == t.lower():
                            disabled_tools.append(enum_val)
                            break
                            
            capabilities = CapabilitiesConfig(
                enable_subagents=enable_subagents,
                enabled_tools=enabled_tools,
                disabled_tools=disabled_tools
            )
        except Exception as ce:
            print(f"Error parsing capabilities: {ce}")
            
    # Setup configuration
    try:
        config_args = {}
        if model_name:
            config_args["model"] = model_name
        if api_key:
            config_args["api_key"] = api_key
        if system_instructions:
            config_args["system_instructions"] = system_instructions
        if capabilities:
            config_args["capabilities"] = capabilities
            
        agent_config = LocalAgentConfig(**config_args)
    except Exception as e:
        err_msg = f"Failed to build LocalAgentConfig: {e}"
        await Database.update_run(
            run_id=run_id,
            status="FAILED",
            error=err_msg,
            execution_time=time.time() - start_time
        )
        return False, "", "", err_msg

    try:
        async with Agent(agent_config) as agent:
            chat_response = await agent.chat(prompt)
            response_text = await chat_response.text()
            
            # Read thoughts if available
            thoughts_str = ""
            try:
                thoughts_val = chat_response.thoughts
                if isinstance(thoughts_val, list):
                    thoughts_str = "\n".join([str(t) for t in thoughts_val])
                elif thoughts_val:
                    thoughts_str = str(thoughts_val)
            except Exception as te:
                print(f"Error extracting thoughts: {te}")
                
            execution_time = time.time() - start_time
            await Database.update_run(
                run_id=run_id,
                status="SUCCESS",
                response=response_text,
                thoughts=thoughts_str,
                execution_time=execution_time
            )
            return True, response_text, thoughts_str, ""
            
    except Exception as e:
        import traceback
        trace = traceback.format_exc()
        err_msg = f"Agent runtime error: {e}\n{trace}"
        print(f"[{time.strftime('%H:%M:%S')}] Run {run_id} failed: {e}")
        execution_time = time.time() - start_time
        await Database.update_run(
            run_id=run_id,
            status="FAILED",
            error=err_msg,
            execution_time=execution_time
        )
        return False, "", "", err_msg

# FastAPI Setup
app = FastAPI(title="Antigravity over HTTP Server")

@app.on_event("startup")
async def startup_event():
    init_db()
    print("Database initialized.")

# Model definitions for Tester requests
class TestRequest(BaseModel):
    method: str
    path: str
    headers: Dict[str, str]
    body: str

class SaveConfigRequest(BaseModel):
    config: str

# ----------------- Dashboard Routes -----------------

@app.get("/", response_class=HTMLResponse)
async def root():
    # Return dashboard directly on root
    return await dashboard()

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    template_path = os.path.join("templates", "dashboard.html")
    if os.path.exists(template_path):
        with open(template_path, "r") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Dashboard Template Not Found</h1>")

@app.get("/dashboard/api/runs")
async def get_runs():
    runs = await Database.get_all_runs(limit=100)
    return {"runs": runs}

@app.get("/dashboard/api/runs/{run_id}")
async def get_run_details(run_id: str):
    run = await Database.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run log not found")
    return {"run": run}

@app.post("/dashboard/api/runs/clear")
async def clear_runs():
    await Database.clear_all_runs()
    return {"status": "SUCCESS"}

@app.get("/dashboard/api/config")
async def get_config():
    filepath = config_manager.filepath
    content = ""
    if os.path.exists(filepath):
        with open(filepath, "r") as f:
            content = f.read()
    return {"config": content, "filename": os.path.basename(filepath)}

@app.post("/dashboard/api/config")
async def save_config(req: SaveConfigRequest):
    try:
        # Validate that the text is valid YAML
        yaml.safe_load(req.config)
        
        with open(config_manager.filepath, "w") as f:
            f.write(req.config)
            
        # Trigger reload immediately
        config_manager.load_config()
        return {"status": "SUCCESS"}
    except Exception as e:
        return {"status": "ERROR", "error": str(e)}

@app.post("/dashboard/api/test-trigger")
async def test_trigger(req: TestRequest):
    # Simulated execution route
    parsed_url = urlparse(req.path)
    path_only = parsed_url.path
    query_string = parsed_url.query
    query_params = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(query_string).items()}
    
    method = req.method.upper()
    endpoint, path_params = config_manager.match_request(method, path_only)
    
    if not endpoint:
        return {
            "status": "ERROR", 
            "error": f"No configuration found matching simulated request: {method} {path_only}"
        }
        
    # Gather body formats
    body = req.body
    json_data = None
    form_data = None
    
    # Try parsing JSON if content-type is json
    headers_lower = {k.lower(): v for k, v in req.headers.items()}
    content_type = headers_lower.get("content-type", "")
    
    if "application/json" in content_type and body:
        try:
            import json
            json_data = json.loads(body)
        except Exception:
            pass
            
    context = {
        "query_params": query_params,
        "query_string": query_string,
        "headers": headers_lower,
        "body": body,
        "json": json_data,
        "post_form": form_data,
        "form": form_data,
        "path_params": path_params,
        "method": method,
        "path": path_only
    }
    
    try:
        rendered_prompt = render_prompt(endpoint["prompt"], context)
    except Exception as e:
        return {"status": "ERROR", "error": f"Jinja2 Template render error: {e}"}
        
    run_id = f"test_{uuid.uuid4().hex[:12]}"
    
    # Render system instructions if provided
    rendered_system_instructions = None
    if endpoint.get("system_instructions"):
        try:
            rendered_system_instructions = render_prompt(endpoint["system_instructions"], context)
        except Exception as e:
            return {"status": "ERROR", "error": f"System instructions template error: {e}"}
            
    # Save the run
    await Database.save_run(
        run_id=run_id,
        method=method,
        path=path_only,
        matched_endpoint=endpoint["path_pattern"],
        request_params=context,
        prompt=rendered_prompt,
        status="RUNNING"
    )
    
    backend = endpoint.get("backend") or config_manager.config.get("backend", "sdk")
    
    # Run agent synchronously for the tester
    success, response_text, thoughts, error_msg = await run_agent_task(
        run_id=run_id,
        prompt=rendered_prompt,
        model_name=endpoint.get("model"),
        api_key=endpoint.get("api_key"),
        system_instructions=rendered_system_instructions,
        capabilities_dict=endpoint.get("capabilities"),
        backend=backend
    )
    
    # Get total run information from database
    db_run = await Database.get_run(run_id)
    execution_time = db_run.get("execution_time") if db_run else None
    
    return {
        "status": "SUCCESS",
        "run_id": run_id,
        "context": context,
        "prompt": rendered_prompt,
        "agent_success": success,
        "response": response_text,
        "thoughts": thoughts,
        "agent_error": error_msg,
        "execution_time": execution_time
    }

# ----------------- Dynamic API Catch-All -----------------

@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def catch_all(request: Request, path: str):
    # Format full path
    full_path = "/" + path
    method = request.method.upper()
    
    # Find matching endpoint pattern
    endpoint, path_params = config_manager.match_request(method, full_path)
    if not endpoint:
        raise HTTPException(
            status_code=404, 
            detail=f"No matching endpoint pattern found for {method} {full_path}"
        )
        
    # Gather request information
    query_params = dict(request.query_params)
    query_string = request.url.query
    
    # Convert header keys to lowercase for standard lookup
    headers = {k.lower(): v for k, v in request.headers.items()}
    
    body = ""
    json_data = None
    form_data = None
    
    try:
        body_bytes = await request.body()
        body = body_bytes.decode("utf-8")
        
        content_type = headers.get("content-type", "")
        if "application/json" in content_type and body:
            try:
                json_data = await request.json()
            except Exception:
                pass
        elif "application/x-www-form-urlencoded" in content_type and body:
            try:
                form = await request.form()
                form_data = dict(form)
            except Exception:
                pass
    except Exception as e:
        print(f"Error parsing request payload: {e}")
        
    # Compose Jinja2 Context
    context = {
        "query_params": query_params,
        "query_string": query_string,
        "headers": headers,
        "body": body,
        "json": json_data,
        "post_form": form_data,
        "form": form_data,
        "path_params": path_params,
        "method": method,
        "path": full_path
    }
    
    # Render prompt
    try:
        rendered_prompt = render_prompt(endpoint["prompt"], context)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Prompt template rendering failure: {e}"
        )
        
    # Render system instructions
    rendered_system_instructions = None
    if endpoint.get("system_instructions"):
        try:
            rendered_system_instructions = render_prompt(endpoint["system_instructions"], context)
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"System instructions rendering failure: {e}"
            )
            
    # Generate Run ID
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    
    # Log run startup
    await Database.save_run(
        run_id=run_id,
        method=method,
        path=full_path,
        matched_endpoint=endpoint["path_pattern"],
        request_params=context,
        prompt=rendered_prompt,
        status="RUNNING"
    )
    
    mode = endpoint.get("mode", "sync")
    model_name = endpoint.get("model")
    api_key = endpoint.get("api_key")
    capabilities_dict = endpoint.get("capabilities")
    backend = endpoint.get("backend", "sdk")
    
    if mode == "background":
        # Run asynchronously in background task
        asyncio.create_task(run_agent_task(
            run_id=run_id,
            prompt=rendered_prompt,
            model_name=model_name,
            api_key=api_key,
            system_instructions=rendered_system_instructions,
            capabilities_dict=capabilities_dict,
            backend=backend
        ))
        
        return JSONResponse(content={
            "status": "RUNNING",
            "run_id": run_id,
            "message": "Agent execution initiated in background.",
            "dashboard_url": f"/dashboard?run_id={run_id}"
        }, status_code=202)
    else:
        # Run synchronously
        success, response_text, thoughts, error_msg = await run_agent_task(
            run_id=run_id,
            prompt=rendered_prompt,
            model_name=model_name,
            api_key=api_key,
            system_instructions=rendered_system_instructions,
            capabilities_dict=capabilities_dict,
            backend=backend
        )
        
        if success:
            # Check format query param for returning JSON instead of raw text
            if query_params.get("format") == "json":
                return {
                    "status": "SUCCESS",
                    "run_id": run_id,
                    "response": response_text,
                    "thoughts": thoughts
                }
            return Response(content=response_text, media_type="text/plain")
        else:
            raise HTTPException(
                status_code=500,
                detail=f"Antigravity execution failed: {error_msg}"
            )

if __name__ == "__main__":
    import uvicorn
    import yaml

    host = "0.0.0.0"
    port = 8000

    # Load host and port dynamically from the parsed config file
    if os.path.exists(CONFIG_FILEPATH):
        try:
            with open(CONFIG_FILEPATH, "r") as f:
                cfg = yaml.safe_load(f) or {}
                server_cfg = cfg.get("server", {})
                host = server_cfg.get("host", host)
                port = int(server_cfg.get("port", port))
        except Exception as e:
            print(f"Error loading bind IP/port from {CONFIG_FILEPATH}: {e}")

    print(f"Starting server on {host}:{port} using configuration: {CONFIG_FILEPATH}...")
    # Enable hot-reloading for development
    uvicorn.run("server:app", host=host, port=port, reload=True)

