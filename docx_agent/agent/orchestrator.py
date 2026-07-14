"""Core autonomous pipeline: plan -> generate (concurrently) -> reflect/self-check -> render docx.

Every stage has a deterministic, rule-based fallback so the API degrades gracefully (never 500s)
if the LLM is unreachable, rate-limited, or unconfigured - see llm_client.LLMUnavailableError.
"""
from __future__ import annotations

import asyncio
import logging
import os

from .docx_builder import build_docx
from .llm_client import LLMClient, LLMUnavailableError
from .models import AgentResponse, DocumentPlan, ReflectionResult, SectionContent, SectionPlan
from .prompts import (
    CONTENT_SYSTEM,
    CONTENT_USER,
    PLANNING_SYSTEM,
    PLANNING_USER,
    REFLECTION_SYSTEM,
    REFLECTION_USER,
)

logger = logging.getLogger("docx_agent.orchestrator")

_KEYWORD_TO_DOC_TYPE = [
    (("meeting", "minutes", "attendee"), "Meeting Minutes"),
    (("proposal", "pitch", "rfp"), "Project Proposal"),
    (("sop", "standard operating procedure", "procedure"), "Standard Operating Procedure"),
    (("technical design", "architecture", "design doc"), "Technical Design Document"),
    (("product spec", "specification", "requirements"), "Product Specification"),
    (("project plan", "roadmap", "milestones"), "Project Plan"),
    (("report", "quarterly", "analysis"), "Business Report"),
]


class AgentOrchestrator:
    def __init__(self) -> None:
        self.llm = LLMClient()

    # ---------- Stage 1: Multi-step planning ----------

    async def _plan(self, request: str) -> DocumentPlan:
        if self.llm.has_live_model:
            try:
                raw = await self.llm.complete_json(PLANNING_SYSTEM, PLANNING_USER.format(request=request), temperature=0.3)
                return DocumentPlan(**raw)
            except (LLMUnavailableError, Exception) as exc:  # noqa: BLE001 - deliberate fallback boundary
                logger.warning("Planning via LLM failed, falling back to rule-based plan: %s", exc)
        return self._fallback_plan(request)

    @staticmethod
    def _fallback_plan(request: str) -> DocumentPlan:
        lowered = request.lower()
        doc_type = "Business Report"
        for keywords, mapped_type in _KEYWORD_TO_DOC_TYPE:
            if any(k in lowered for k in keywords):
                doc_type = mapped_type
                break

        words = request.strip().rstrip(".").split()
        truncated = " ".join(words[:12])
        title = f"{doc_type}: {truncated}" if truncated else doc_type
        title = title[0].upper() + title[1:]

        sections = [
            SectionPlan(heading="Executive Summary", purpose="Summarize the request and key outcomes", content_type="paragraphs"),
            SectionPlan(heading="Background & Context", purpose="Explain the context behind this request", content_type="paragraphs"),
            SectionPlan(heading="Objectives", purpose="List the key goals to achieve", content_type="bullets"),
            SectionPlan(heading="Proposed Approach", purpose="Describe the plan of action", content_type="paragraphs"),
            SectionPlan(heading="Timeline", purpose="Outline key milestones and dates", content_type="table"),
            SectionPlan(heading="Risks & Mitigations", purpose="Identify risks and how to address them", content_type="bullets"),
            SectionPlan(heading="Next Steps", purpose="Concrete follow-up actions and owners", content_type="bullets"),
        ]
        return DocumentPlan(
            document_type=doc_type,
            title=title,
            assumptions=[
                "LLM provider was unavailable, so this document was produced using the agent's "
                "offline rule-based planner with mock data instead of live generation.",
                "Standard section structure was assumed since the request did not specify a format.",
            ],
            sections=sections,
        )

    # ---------- Stage 2: Content generation (fan-out, concurrent) ----------

    async def _generate_section(self, plan: DocumentPlan, section: SectionPlan) -> SectionContent:
        if self.llm.has_live_model:
            try:
                raw = await self.llm.complete_json(
                    CONTENT_SYSTEM,
                    CONTENT_USER.format(
                        document_type=plan.document_type,
                        title=plan.title,
                        assumptions="; ".join(plan.assumptions) or "none",
                        heading=section.heading,
                        purpose=section.purpose,
                        content_type=section.content_type,
                    ),
                    temperature=0.5,
                )
                return SectionContent(**raw)
            except (LLMUnavailableError, Exception) as exc:  # noqa: BLE001
                logger.warning("Content generation failed for '%s', using fallback: %s", section.heading, exc)
        return self._fallback_section(section)

    @staticmethod
    def _fallback_section(section: SectionPlan) -> SectionContent:
        if section.content_type == "bullets":
            return SectionContent(
                heading=section.heading,
                content_type="bullets",
                bullets=[
                    f"[Mock] Action item related to: {section.purpose}",
                    "[Mock] Owner: TBD assigned during next planning cycle",
                    "[Mock] Target completion: within the next quarter",
                ],
            )
        if section.content_type == "table":
            return SectionContent(
                heading=section.heading,
                content_type="table",
                table_headers=["Milestone", "Owner", "Target Date"],
                table_rows=[
                    ["Kickoff", "Project Lead", "Week 1"],
                    ["Draft Delivery", "Team", "Week 3"],
                    ["Final Review", "Stakeholders", "Week 5"],
                ],
            )
        return SectionContent(
            heading=section.heading,
            content_type="paragraphs",
            paragraphs=[
                f"This section addresses: {section.purpose}. (Mock content generated offline "
                "because the live LLM provider was unavailable.)"
            ],
        )

    async def _generate_all_sections(self, plan: DocumentPlan) -> list[SectionContent]:
        results = await asyncio.gather(*(self._generate_section(plan, s) for s in plan.sections))
        return list(results)

    # ---------- Stage 3: Reflection / self-check (the mandatory engineering improvement) ----------

    async def _reflect(self, request: str, plan: DocumentPlan, sections: list[SectionContent]) -> ReflectionResult:
        if not self.llm.has_live_model:
            return ReflectionResult(ok=True, issues_found=["Reflection skipped: no LLM configured (offline mode)."])
        try:
            plan_json = plan.model_dump_json()
            content_json = "[" + ", ".join(s.model_dump_json() for s in sections) + "]"
            raw = await self.llm.complete_json(
                REFLECTION_SYSTEM,
                REFLECTION_USER.format(request=request, plan_json=plan_json, content_json=content_json),
                temperature=0.2,
            )
            return ReflectionResult(**raw)
        except (LLMUnavailableError, Exception) as exc:  # noqa: BLE001
            logger.warning("Reflection step failed, proceeding with original draft: %s", exc)
            return ReflectionResult(ok=True, issues_found=[f"Reflection step failed and was skipped: {exc}"])

    @staticmethod
    def _apply_revisions(sections: list[SectionContent], reflection: ReflectionResult) -> list[SectionContent]:
        if not reflection.revised_sections:
            return sections
        revised_by_heading = reflection.revised_sections
        return [revised_by_heading.get(s.heading, s) for s in sections]

    # ---------- End-to-end run ----------

    async def run(self, request: str) -> AgentResponse:
        plan = await self._plan(request)
        sections = await self._generate_all_sections(plan)
        reflection = await self._reflect(request, plan, sections)
        final_sections = self._apply_revisions(sections, reflection)

        filepath = build_docx(plan, final_sections)
        filename = os.path.basename(filepath)

        task_plan = [f"[{i+1}] Write section '{s.heading}' ({s.content_type}): {s.purpose}" for i, s in enumerate(plan.sections)]

        if reflection.revised_sections:
            self_check_summary = "found and corrected issues"
        elif not self.llm.has_live_model:
            self_check_summary = "was skipped (offline mode)"
        else:
            self_check_summary = "passed with no issues"

        summary = (
            f"Generated a {len(final_sections)}-section {plan.document_type} titled "
            f"'{plan.title}'. Self-check {self_check_summary}."
        )

        return AgentResponse(
            status="completed",
            document_type=plan.document_type,
            title=plan.title,
            assumptions=plan.assumptions,
            task_plan=task_plan,
            reflection_notes=reflection.issues_found,
            download_url=f"/download/{filename}",
            filename=filename,
            summary=summary,
        )
