import copy

import pytest

from tests.conftest import KEY, STRONG, FakeGemini, make_client

TEXT = "Priya Raman\nBackend Software Engineer SECRET-RESUME-TEXT"


def test_health(client):
    r = client.get("/api/health")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ok" and body["configured"] is True and body["provider"] == "gemini"
    assert body["clientKeys"] is True and body["defaultModel"] in body["models"]


def test_resume_structure(client, fake):
    r = client.post("/api/resume/structure", json={"resumeText": TEXT})
    assert r.status_code == 200
    assert r.json()["name"] == "Priya Raman" and r.json()["experience"][0]["company"] == "Northwind Logistics"
    assert fake.count("P1") == 1
    assert fake.calls[0][1].headers["x-goog-api-key"] == KEY


def test_jd_analyze(client, fake):
    r = client.post("/api/jd/analyze", json={"jdText": "Backend Engineer, Python, AWS"})
    assert r.status_code == 200
    assert r.json()["mustHave"] == ["Python", "AWS", "Docker"] and r.json()["keywordsWithSynonyms"][0]["weight"] == 2
    assert fake.count("P2") == 1


def test_requirements_fit_keeps_title_domain_relevance(client, fake, strong_dict, jd_data):
    r = client.post("/api/requirements/fit", json={"resume": strong_dict, "jd": jd_data})
    assert r.status_code == 200 and r.json()["titleDomainRelevance"] == 0.8
    assert r.json()["items"][0]["status"] == "met"
    assert fake.count("P3") == 1


def test_fit_without_must_haves_skips_gemini(client, fake, strong_dict, jd_data):
    jd_data["mustHave"] = []
    r = client.post("/api/requirements/fit", json={"resume": strong_dict, "jd": jd_data})
    assert r.json() == {"items": [], "titleDomainRelevance": 0.5, "notes": ""}
    assert fake.calls == []


def test_analyze_runs_p1_p2_then_p3(client, fake):
    r = client.post("/api/analyze", json={"resumeText": TEXT, "jdText": "JD text"})
    assert r.status_code == 200
    assert set(r.json()) == {"resume", "jd", "fit"}
    assert [k for k, *_ in fake.calls][-1] == "P3" and fake.count("P1") == fake.count("P2") == 1


def test_clamps_and_defaults_model_output():
    fake = FakeGemini(jd={"title": "X", "seniority": "", "mustHave": [], "niceToHave": [], "responsibilities": [],
                          "keywordsWithSynonyms": [{"term": "a", "synonyms": [], "weight": 9}], "yearsRequired": None})
    c = make_client(fake)
    r = c.post("/api/jd/analyze", json={"jdText": "x"})
    assert r.json()["keywordsWithSynonyms"][0]["weight"] == 3 and r.json()["yearsRequired"] is None


def test_model_selection_and_allowlist(client, fake):
    client.post("/api/jd/analyze", json={"jdText": "x", "model": "gemini-3.6-flash"})
    assert "/gemini-3.6-flash:generateContent" in str(fake.calls[0][1].url)
    r = client.post("/api/jd/analyze", json={"jdText": "x", "model": "evil/../model"})
    assert r.status_code == 400 and r.json()["error"]["kind"] == "bad_request"
    assert len(fake.calls) == 1


def test_validation_errors_use_error_shape_and_do_not_echo_input(client):
    r = client.post("/api/jd/analyze", json={"jdText": ""})
    assert r.status_code == 422 and r.json()["error"]["kind"] == "bad_request"
    big = client.post("/api/resume/structure", json={"resumeText": "SECRET-" + "a" * 50_001})
    assert big.status_code == 422 and "SECRET" not in big.text


def test_body_size_limit():
    c = make_client(FakeGemini(), MAX_BODY_BYTES=100)
    r = c.post("/api/jd/analyze", json={"jdText": "x" * 500})
    assert r.status_code == 413 and r.json()["error"]["kind"] == "bad_request"


def test_no_key_is_503():
    c = make_client(FakeGemini(), GEMINI_API_KEY="")
    r = c.post("/api/jd/analyze", json={"jdText": "x"})
    assert r.status_code == 503 and r.json()["error"]["kind"] == "no_key"
    assert c.get("/api/health").json()["configured"] is False


def test_upstream_auth_error_is_clean_json():
    import httpx
    fake = FakeGemini()
    fake.transport = httpx.MockTransport(lambda req: httpx.Response(403, json={"error": {"message": "bad key"}}))
    c = make_client(fake)
    r = c.post("/api/jd/analyze", json={"jdText": "SECRET-JD"})
    assert r.status_code == 502 and r.json() == {"error": {"kind": "auth", "message": r.json()["error"]["message"]}}
    assert KEY not in r.text and "SECRET-JD" not in r.text


def test_quota_maps_to_429():
    import httpx
    fake = FakeGemini()
    fake.transport = httpx.MockTransport(lambda req: httpx.Response(429, json={}))
    r = make_client(fake).post("/api/jd/analyze", json={"jdText": "x"})
    assert r.status_code == 429 and r.json()["error"]["kind"] == "quota"


def test_rate_limit_applies_to_gemini_endpoints_not_health():
    c = make_client(FakeGemini(), RATE_LIMIT_PER_MINUTE=3)
    for _ in range(3):
        assert c.post("/api/jd/analyze", json={"jdText": "x"}).status_code == 200
    r = c.post("/api/jd/analyze", json={"jdText": "x"})
    assert r.status_code == 429 and r.json()["error"]["kind"] == "quota" and r.headers["retry-after"]
    assert c.get("/api/health").status_code == 200


def test_cors_preflight_allows_configured_origin_only():
    c = make_client(FakeGemini(), CORS_ORIGINS="https://ats-score-builder-web.example.com")
    ok = c.options("/api/analyze", headers={"Origin": "https://ats-score-builder-web.example.com", "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Headers": "content-type"})
    assert ok.headers["access-control-allow-origin"] == "https://ats-score-builder-web.example.com"
    bad = c.options("/api/analyze", headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers


# ---------- /api/fix/rewrite ----------

def rewrite_body(strong_dict, jd_data, **extra):
    return {"resume": strong_dict, "jd": jd_data,
            "report": {"missingKeywords": [{"term": "Terraform", "evidenceInResume": True, "points": 3}], "topFixes": ["Add Terraform"], "total": 50},
            "tickedSkills": [], **extra}


def honest(strong_dict):
    r = copy.deepcopy(strong_dict)
    r["headline"] = "Senior Backend Engineer (Python, AWS)"
    return {"resume": r, "changes": [{"field": "headline", "before": "x", "after": "y", "reason": "JD terms"}]}


def fabricated(strong_dict):
    r = copy.deepcopy(strong_dict)
    r["experience"][0]["bullets"][2] = "Mentored 40 engineers through code reviews and design docs"
    return {"resume": r, "changes": []}


def test_rewrite_clean_first_time(strong_dict, jd_data):
    fake = FakeGemini(rewrites=[honest(STRONG)])
    r = make_client(fake).post("/api/fix/rewrite", json=rewrite_body(strong_dict, jd_data))
    assert r.status_code == 200
    body = r.json()
    assert body["guard"] == {"ok": True, "violations": []}
    assert body["resume"]["headline"].startswith("Senior Backend") and body["changes"][0]["field"] == "headline"
    assert fake.count("P4") == 1
    p = fake.prompts("P4")[0]
    assert '"term":"Terraform","evidenceInResume":true' in p and "Add Terraform" in p and "REJECTED" not in p


def test_rewrite_fabrication_is_sent_back_once_then_ok(strong_dict, jd_data):
    fake = FakeGemini(rewrites=[fabricated(STRONG), honest(STRONG)])
    r = make_client(fake).post("/api/fix/rewrite", json=rewrite_body(strong_dict, jd_data))
    body = r.json()
    assert r.status_code == 200 and body["guard"]["ok"] is True
    assert fake.count("P4") == 2
    assert "REJECTED" not in fake.prompts("P4")[0]
    assert "YOUR PREVIOUS REWRITE WAS REJECTED" in fake.prompts("P4")[1]
    assert "New number not in the original resume: 40" in fake.prompts("P4")[1]
    assert body["resume"]["headline"].startswith("Senior Backend")


def test_rewrite_bad_twice_returns_original_and_violations(strong_dict, jd_data):
    fake = FakeGemini(rewrites=[fabricated(STRONG), fabricated(STRONG)])
    r = make_client(fake).post("/api/fix/rewrite", json=rewrite_body(strong_dict, jd_data))
    body = r.json()
    assert r.status_code == 200 and fake.count("P4") == 2
    assert body["guard"]["ok"] is False and any("40" in v for v in body["guard"]["violations"])
    from app.schemas import Resume
    assert Resume.model_validate(body["resume"]) == Resume.model_validate(strong_dict)
    assert body["changes"] == []


def test_rewrite_guard_uses_original_when_given(strong_dict, jd_data):
    """Iteration 2 rewrites an accepted resume but must still be guarded against the user's untouched original."""
    current = honest(STRONG)["resume"]
    out = copy.deepcopy(current)
    out["skills"][0]["items"].append("Rust")
    fake = FakeGemini(rewrites=[{"resume": out, "changes": []}, honest(STRONG)])
    body = rewrite_body(current, jd_data, original=strong_dict)
    r = make_client(fake).post("/api/fix/rewrite", json=body)
    assert 'Skill not in the original resume or the confirmed list: "Rust"' in fake.prompts("P4")[1]
    assert r.json()["guard"]["ok"] is True


def test_rewrite_ticked_skill_allowed(strong_dict, jd_data):
    out = copy.deepcopy(strong_dict)
    out["skills"][0]["items"].append("Rust")
    fake = FakeGemini(rewrites=[{"resume": out, "changes": []}])
    r = make_client(fake).post("/api/fix/rewrite", json=rewrite_body(strong_dict, jd_data, tickedSkills=["Rust"]))
    assert r.json()["guard"]["ok"] is True and fake.count("P4") == 1
