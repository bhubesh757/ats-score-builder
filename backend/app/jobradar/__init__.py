"""Job Radar: collects jobs every 6 hours, filters and scores them against your skills, keeps run history and logs,
and hands chosen jobs to ApplyForge.

The pipeline is an agent workflow (see pipeline/agents.py). Every agent gets the same LLM client, built once per run
from the ATS app's own provider settings (LLM_PROVIDER / GEMINI_* / OPENAI_*), so all agents use the same model.

Left out on purpose: logging in to or scraping LinkedIn or Naukri, solving CAPTCHAs, and submitting applications.
LinkedIn and Naukri jobs arrive only through their alert emails, read with a read-only Gmail token.
"""
