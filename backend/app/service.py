"""Orchestration of the prompts (P1-P5) on top of any LLM provider (app/llm.py)."""
import asyncio

from .context import restore_contact
from .llm import LLMClient
from .outreach import check_outreach, template_outreach
from .guard import check_fabrication
from .prompts import (
    FixerContext, fixer_prompt, jd_analysis_prompt, outreach_prompt, requirements_fit_prompt, resume_to_json_prompt,
)
from .schemas import (
    FIT_JSON_SCHEMA, FIXER_JSON_SCHEMA, JD, JD_JSON_SCHEMA, OUTREACH_JSON_SCHEMA, RESUME_JSON_SCHEMA,
    PING_JSON_SCHEMA, AnalyzeResp, Fit, Ping, FixerOutput, Guard, Outreach, OutreachReq, OutreachResp, Resume, RewriteReq, RewriteResp,
)


async def ping(c: LLMClient) -> bool:
    """Smallest real call: proves the key, the model and the account's credits in one round trip."""
    out = await c.generate_json(
        system="You are a health check. Answer with JSON only.", prompt='Return {"ok": true}.',
        json_schema=PING_JSON_SCHEMA, model_cls=Ping, task="ping",
    )
    return out.ok


async def structure_resume(c: LLMClient, resume_text: str) -> Resume:
    p = resume_to_json_prompt(resume_text)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=RESUME_JSON_SCHEMA, model_cls=Resume,
                                 task="structure", inputs={"resumeText": resume_text})


async def analyze_jd(c: LLMClient, jd_text: str) -> JD:
    p = jd_analysis_prompt(jd_text)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=JD_JSON_SCHEMA, model_cls=JD,
                                 task="jd", inputs={"jdText": jd_text})


async def requirements_fit(c: LLMClient, resume: Resume, jd: JD) -> Fit:
    if not jd.mustHave:  # nothing to judge; skip the model call
        return Fit(items=[], titleDomainRelevance=0.5, notes="")
    p = requirements_fit_prompt(resume, jd)
    return await c.generate_json(system=p.system, prompt=p.prompt, json_schema=FIT_JSON_SCHEMA, model_cls=Fit,
                                 task="fit", inputs={"resume": resume, "jd": jd})


async def analyze(c: LLMClient, resume_text: str, jd_text: str) -> AnalyzeResp:
    """P1 and P2 in parallel, then P3."""
    resume, jd = await asyncio.gather(structure_resume(c, resume_text), analyze_jd(c, jd_text))
    fit = await requirements_fit(c, resume, jd)
    return AnalyzeResp(resume=resume, jd=jd, fit=fit)


async def rewrite_with_guard(c: LLMClient, req: RewriteReq) -> RewriteResp:
    """P4 -> fabrication guard -> on violations send them back once -> still failing: original + guard.ok=False."""
    original = req.original or req.resume
    synonyms = req.jd.keywordsWithSynonyms

    async def rewrite(violations: list[str]) -> FixerOutput:
        p = fixer_prompt(FixerContext(
            resume=req.resume, jd=req.jd,
            missing=[{"term": m.term, "evidenceInResume": m.evidenceInResume} for m in req.report.missingKeywords],
            top_fixes=req.report.topFixes, ticked_skills=req.tickedSkills, violations=violations,
        ))
        out = await c.generate_json(
            system=p.system, prompt=p.prompt, json_schema=FIXER_JSON_SCHEMA, model_cls=FixerOutput,
            task="rewrite", inputs={"resume": req.resume, "jd": req.jd, "ticked": req.tickedSkills,
                    "missing": [m.term for m in req.report.missingKeywords]},
        )
        # Contact details were not sent to the model (app/context.py); put the user's own back.
        return out.model_copy(update={"resume": restore_contact(out.resume, req.resume)})

    out = await rewrite([])
    guard = check_fabrication(original, out.resume, req.tickedSkills, synonyms)
    if not guard.ok:
        out = await rewrite(guard.violations)
        guard = check_fabrication(original, out.resume, req.tickedSkills, synonyms)
        if not guard.ok:
            return RewriteResp(resume=req.resume, changes=[], guard=Guard(ok=False, violations=guard.violations))
    return RewriteResp(resume=out.resume, changes=out.changes, guard=Guard(ok=True, violations=[]))


async def outreach(c: LLMClient, req: OutreachReq) -> OutreachResp:
    """P5 -> outreach guard -> one retry with the violations -> still failing: the honest template (source="template")."""
    company = (req.company or req.jd.company or "").strip()
    referrer, url, job_id = (req.referrerName or "").strip(), (req.jobUrl or "").strip(), (req.jobId or "").strip()
    extra = " ".join([company, url, job_id, referrer])

    async def draft(violations: list[str]) -> Outreach:
        p = outreach_prompt(req.resume, req.jd, company, referrer, url, job_id, violations)
        return await c.generate_json(
            system=p.system, prompt=p.prompt, json_schema=OUTREACH_JSON_SCHEMA, model_cls=Outreach,
            task="outreach",
            inputs={"resume": req.resume, "jd": req.jd, "company": company, "referrer": referrer, "jobUrl": url, "jobId": job_id},
        )

    out = await draft([])
    v = check_outreach(req.resume, req.jd, out, extra)
    if v:
        out = await draft(v)
        v = check_outreach(req.resume, req.jd, out, extra)
    if v:
        tpl = template_outreach(req.resume, req.jd, company, referrer, url, job_id)
        return OutreachResp(**tpl.model_dump(), guard=Guard(ok=False, violations=v), source="template")
    return OutreachResp(**out.model_dump(), guard=Guard(ok=True, violations=[]), source="ai")
