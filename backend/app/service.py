"""Orchestration of the four prompts (P1-P4) on top of a GeminiClient."""
import asyncio

from .gemini import GeminiClient
from .guard import check_fabrication
from .prompts import (
    FixerContext, fixer_prompt, jd_analysis_prompt, requirements_fit_prompt, resume_to_json_prompt,
)
from .schemas import (
    FIT_JSON_SCHEMA, FIXER_JSON_SCHEMA, JD, JD_JSON_SCHEMA, RESUME_JSON_SCHEMA,
    AnalyzeResp, Fit, FixerOutput, Guard, Resume, RewriteReq, RewriteResp,
)


async def structure_resume(c: GeminiClient, resume_text: str) -> Resume:
    p = resume_to_json_prompt(resume_text)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=RESUME_JSON_SCHEMA, model_cls=Resume)


async def analyze_jd(c: GeminiClient, jd_text: str) -> JD:
    p = jd_analysis_prompt(jd_text)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=JD_JSON_SCHEMA, model_cls=JD)


async def requirements_fit(c: GeminiClient, resume: Resume, jd: JD) -> Fit:
    if not jd.mustHave:  # nothing to judge; skip the model call
        return Fit(items=[], titleDomainRelevance=0.5, notes="")
    p = requirements_fit_prompt(resume, jd)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=FIT_JSON_SCHEMA, model_cls=Fit)


async def analyze(c: GeminiClient, resume_text: str, jd_text: str) -> AnalyzeResp:
    """P1 and P2 in parallel, then P3."""
    resume, jd = await asyncio.gather(structure_resume(c, resume_text), analyze_jd(c, jd_text))
    fit = await requirements_fit(c, resume, jd)
    return AnalyzeResp(resume=resume, jd=jd, fit=fit)


async def rewrite_with_guard(c: GeminiClient, req: RewriteReq) -> RewriteResp:
    """P4 -> fabrication guard -> on violations send them back once -> still failing: original + guard.ok=False."""
    original = req.original or req.resume
    synonyms = req.jd.keywordsWithSynonyms

    async def rewrite(violations: list[str]) -> FixerOutput:
        p = fixer_prompt(FixerContext(
            resume=req.resume, jd=req.jd,
            missing=[{"term": m.term, "evidenceInResume": m.evidenceInResume} for m in req.report.missingKeywords],
            top_fixes=req.report.topFixes, ticked_skills=req.tickedSkills, violations=violations,
        ))
        return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=FIXER_JSON_SCHEMA, model_cls=FixerOutput)

    out = await rewrite([])
    guard = check_fabrication(original, out.resume, req.tickedSkills, synonyms)
    if not guard.ok:
        out = await rewrite(guard.violations)
        guard = check_fabrication(original, out.resume, req.tickedSkills, synonyms)
        if not guard.ok:
            return RewriteResp(resume=req.resume, changes=[], guard=Guard(ok=False, violations=guard.violations))
    return RewriteResp(resume=out.resume, changes=out.changes, guard=Guard(ok=True, violations=[]))
