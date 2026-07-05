import sqlite3
import json
import asyncio
from datetime import datetime
from typing import List, Dict, Any, Optional

DB_PATH = "runs.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            timestamp TEXT,
            method TEXT,
            path TEXT,
            matched_endpoint TEXT,
            request_params TEXT,
            prompt TEXT,
            response TEXT,
            thoughts TEXT,
            status TEXT,
            error TEXT,
            execution_time REAL
        )
    """)
    conn.commit()
    conn.close()

class Database:
    @staticmethod
    async def save_run(
        run_id: str,
        method: str,
        path: str,
        matched_endpoint: str,
        request_params: dict,
        prompt: str,
        status: str = "PENDING"
    ):
        def _save():
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            timestamp = datetime.utcnow().isoformat()
            cursor.execute(
                """
                INSERT OR REPLACE INTO runs 
                (id, timestamp, method, path, matched_endpoint, request_params, prompt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    timestamp,
                    method,
                    path,
                    matched_endpoint,
                    json.dumps(request_params),
                    prompt,
                    status
                )
            )
            conn.commit()
            conn.close()
        await asyncio.to_thread(_save)

    @staticmethod
    async def update_run(
        run_id: str,
        status: str,
        response: Optional[str] = None,
        thoughts: Optional[str] = None,
        error: Optional[str] = None,
        execution_time: Optional[float] = None
    ):
        def _update():
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            
            updates = []
            params = []
            
            updates.append("status = ?")
            params.append(status)
            
            if response is not None:
                updates.append("response = ?")
                params.append(response)
            if thoughts is not None:
                updates.append("thoughts = ?")
                params.append(thoughts)
            if error is not None:
                updates.append("error = ?")
                params.append(error)
            if execution_time is not None:
                updates.append("execution_time = ?")
                params.append(execution_time)
                
            params.append(run_id)
            query = f"UPDATE runs SET {', '.join(updates)} WHERE id = ?"
            cursor.execute(query, params)
            conn.commit()
            conn.close()
        await asyncio.to_thread(_update)

    @staticmethod
    async def get_all_runs(limit: int = 100) -> List[Dict[str, Any]]:
        def _get():
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM runs ORDER BY timestamp DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        return await asyncio.to_thread(_get)

    @staticmethod
    async def get_run(run_id: str) -> Optional[Dict[str, Any]]:
        def _get():
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM runs WHERE id = ?", (run_id,))
            row = cursor.fetchone()
            conn.close()
            return dict(row) if row else None
        return await asyncio.to_thread(_get)

    @staticmethod
    async def clear_all_runs():
        def _clear():
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM runs")
            conn.commit()
            conn.close()
        await asyncio.to_thread(_clear)
