# Autonomous Document Agent

A FastAPI service that takes a natural-language request, autonomously plans a business document,
generates its content, self-checks it, and returns a polished `.docx` file.

## Architecture

```
POST /agent {"request": "..."}
        |
        v
 1. PLAN     - LLM decides document_type, title, assumptions, and a list of sections
               (each with a heading, purpose, and content_type: paragraphs/bullets/table)
        |
        v
 2. GENERATE - one concurrent LLM call per section (asyncio.gather), each producing
               structured JSON content matching its content_type
        |
        v
 3. REFLECT  - a dedicated self-check LLM call reviews the full draft against the plan
               and the original request; returns issues found + corrected sections
        |
        v
 4. RENDER   - python-docx builds a formatted Word document (title page, headings,
               bullet lists, tables) from the (possibly revised) sections
        |
        v
 AgentResponse JSON { task_plan, assumptions, reflection_notes, download_url, ... }
 GET /download/{filename} serves the .docx
```

Every stage (plan / generate / reflect) has a deterministic, rule-based fallback so the API never
hard-fails, even with no API key or if the LLM provider errors out (see `agent/llm_client.py`
retry-with-backoff and `agent/orchestrator.py` fallback methods).

## Files

- `main.py` - FastAPI app, `/agent`, `/download/{filename}`, `/health`
- `agent/models.py` - Pydantic schemas for plan, content, reflection, and API request/response
- `agent/prompts.py` - system/user prompt templates for planning, content generation, reflection
- `agent/llm_client.py` - Groq (OpenAI-compatible) async client, JSON extraction, retry/backoff
- `agent/orchestrator.py` - the pipeline: plan -> generate -> reflect -> render
- `agent/docx_builder.py` - renders the final plan+content into a styled `.docx`

## Setup

```bash
cd docx_agent
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add a free Groq key from https://console.groq.com/keys
uvicorn main:app --reload
```

Without a `GROQ_API_KEY`, the service still runs end-to-end using the offline rule-based
planner/content generator (clearly labeled as mock/offline in the output) — useful for testing
the API surface without any credentials.

## The mandatory engineering improvement: Reflection / Self-Check

**What:** After generating all section content, a dedicated LLM call (`_reflect` in
`orchestrator.py`) re-reads the original request, the generated plan, and the full draft, and
checks for: missing/empty sections, content that doesn't fulfill its stated purpose, leftover
placeholders, cross-section inconsistency, and whether the document actually answers the user's
request. It returns `ok`, a list of `issues_found`, and `revised_sections` for anything that needs
fixing, which are then spliced back into the final draft before rendering.

**Why this one:** The other candidates (RAG, memory, tool calling) don't map naturally onto a
single-shot "generate a document" task — there's no external knowledge base to retrieve from, no
multi-turn conversation to remember, and no external tool to call. But LLM-generated multi-section
documents are exactly the kind of output that silently degrades (an empty section, a contradiction
between the risks section and the timeline, a stray placeholder) without a human in the loop.
Reflection is the improvement that most directly increases the *quality and reliability* of the
final artifact rather than just extending the pipeline's surface area.

**How it improves the agent:** It turns a single-pass "hope it's good" pipeline into a two-pass
generate-then-verify pipeline, catching a class of failure (incomplete or inconsistent sections)
that the planning stage cannot see. It's also the natural place to report *why* something was
changed — the `reflection_notes` field in the API response makes the self-check's findings visible
to the caller, not just silently applied.

(A secondary, non-mandatory improvement is also present for robustness: every LLM call is wrapped
with retry + exponential backoff, and every stage has an offline fallback, so a transient provider
error never surfaces as a 500 to the caller.)

## Test Inputs

**1. Standard business request:**
```json
{"request": "Create meeting minutes for our weekly engineering standup covering sprint progress, blockers, and action items."}
```
Produces a "Meeting Minutes" document with attendee/agenda-style sections and an action-items table.

**2. Complex / ambiguous request:**
```json
{"request": "We need something for the board about our new AI feature - budget's not finalized, timeline keeps changing, and marketing wants it to also work as a sales pitch. Just put together whatever makes sense."}
```
This has conflicting requirements (internal board doc vs. external sales pitch), missing data
(no finalized budget/timeline), and no explicit document type. The agent must autonomously decide
the document type (e.g. "Project Proposal" or "Business Report"), state its assumptions explicitly
(e.g. "assumed a board-facing proposal format with a separate summary suitable for reuse in sales
contexts", "used placeholder budget ranges pending finance sign-off"), and still produce a complete
document rather than asking a clarifying question.

## API

```bash
curl -X POST http://localhost:8000/agent \
  -H "Content-Type: application/json" \
  -d '{"request": "Create meeting minutes for our weekly engineering standup covering sprint progress, blockers, and action items."}'
```

Response includes `download_url`; fetch the file with:
```bash
curl -O -J http://localhost:8000/download/<filename-from-response>.docx
```

## Design tradeoffs worth calling out

- **Autonomous planning vs. deterministic workflow:** the section plan is LLM-generated per
  request rather than a fixed template per document type, so novel/ambiguous requests still
  produce a sensible structure — at the cost of less predictable output shape than a hardcoded
  template engine would give.
- **Speed vs. cost/quality:** section generation is fanned out concurrently (`asyncio.gather`)
  rather than one giant single-call generation, trading a few more LLM requests for better
  per-section quality and lower latency than a sequential loop.
- **Simplicity vs. extensibility:** the pipeline is a fixed 4-stage sequence rather than a
  general-purpose agent loop with dynamic tool selection (e.g. LangGraph state machine). This
  keeps the code easy to reason about and debug, at the cost of not generalizing to tasks that
  need arbitrary tool use or multi-turn back-and-forth with the user.
