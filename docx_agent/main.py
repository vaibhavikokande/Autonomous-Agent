"""FastAPI entrypoint for the autonomous document-generation agent.

POST /agent {"request": "..."}  -> plans, generates, self-checks, and returns a .docx document.
GET  /download/{filename}        -> serves a previously generated document.
GET  /health                     -> liveness + whether a live LLM is configured.
"""
from __future__ import annotations

import logging
import os

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from agent.models import AgentRequest, AgentResponse
from agent.orchestrator import AgentOrchestrator
from agent.docx_builder import OUTPUT_DIR

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("docx_agent.api")

app = FastAPI(
    title="Autonomous Document Agent",
    description="Accepts a natural language request, autonomously plans and generates a polished Word document.",
    version="1.0.0",
)

# Allows the standalone demo frontend (served separately, e.g. on :3000) to call this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

orchestrator = AgentOrchestrator()


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "live_llm_configured": orchestrator.llm.has_live_model}


@app.post("/agent", response_model=AgentResponse)
async def run_agent(payload: AgentRequest) -> AgentResponse:
    try:
        return await orchestrator.run(payload.request)
    except Exception as exc:  # noqa: BLE001 - top-level safety net, all stages already have fallbacks
        logger.exception("Agent run failed unexpectedly")
        raise HTTPException(status_code=500, detail=f"Agent failed to complete the request: {exc}") from exc


@app.get("/download/{filename}")
async def download(filename: str) -> FileResponse:
    safe_name = os.path.basename(filename)  # prevent path traversal
    filepath = os.path.join(OUTPUT_DIR, safe_name)
    if not os.path.isfile(filepath):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        filepath,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=safe_name,
    )
