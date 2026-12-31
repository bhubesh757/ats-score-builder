# Moving Job Radar into Kindred

1. Copy `backend/app/jobradar/` into Kindred's backend. It imports four things from the ATS app:
   `app.config.Settings` (Job Radar env vars), `app.llm` (`make_client`, `provider_configured`, `LLMError`),
   `app.service.analyze_jd` / `structure_resume` (prompts P1, P2), and `app.mock_llm` (offline answers, keyword
   vocabulary). Copy those or point the imports at Kindred's own LLM layer.
2. Register the router (`app.jobradar.api.router`) and set `app.state.jobradar` the way `app/main.py` does, including
   the lifespan (recover interrupted runs, start the scheduler on one process only).
3. If Kindred uses SQLAlchemy/Postgres, rewrite `store.py` (one class, every query in it); the rest does not touch SQL.
4. Copy `src/jobradar/` and the rail button / `onTailor` wiring from `src/App.tsx`.
5. Keep the tests: `backend/tests/test_jobradar_*.py`, `tests/jobradar*.test.ts`, and regenerate the contract
   fixtures with `uv run python scripts/jobradar_contract_fixtures.py`.
