"""Outreach drafts (P5): the /api/outreach route, the outreach guard and the template fallback, against a fake Gemini."""
import copy

from app.outreach import check_outreach, matched_skills, template_outreach
from app.schemas import JD, LINKEDIN_NOTE_MAX, EmailDraft, Outreach, Resume
from tests.conftest import JD_DATA, STRONG, FakeGemini, make_client


def good_drafts() -> dict:
    return {
        "referralEmail": {
            "subject": "Referral request: Backend Engineer at Acme",
            "body": "Hi Dana,\n\nI'm Priya, a Senior Software Engineer at Northwind Logistics. I led the move of 14 endpoints "
                    "to Python microservices on AWS and cut p95 latency by 35%. Would you refer me?\n\nThanks,\nPriya",
        },
        "linkedinNote": "Hi Dana, I'm applying for the Backend Engineer role at Acme. I work with Python, AWS and Docker. "
                        "Would you be open to a referral? Thanks, Priya",
        "linkedinMessage": "Hi Dana, thanks for connecting. I'm applying for the Backend Engineer role at Acme. "
                           "Would you be willing to refer me? Thank you, Priya",
    }


def body(**extra) -> dict:
    return {"resume": copy.deepcopy(STRONG), "jd": copy.deepcopy(JD_DATA), "company": "Acme", "referrerName": "Dana", **extra}


def test_route_returns_ai_drafts_when_the_guard_passes():
    fake = FakeGemini(outreach=[good_drafts()])
    r = make_client(fake).post("/api/outreach", json=body())
    assert r.status_code == 200
    j = r.json()
    assert j["source"] == "ai" and j["guard"] == {"ok": True, "violations": []}
    assert j["referralEmail"]["subject"].startswith("Referral request")
    assert fake.count("P5") == 1
    p = fake.prompts("P5")[0]
    assert "COMPANY: Acme" in p and "REFERRER NAME: Dana" in p and "Northwind Logistics" in p


def test_invented_number_is_sent_back_once_then_accepted():
    bad = good_drafts()
    bad["referralEmail"]["body"] += " I have 9 years of Kubernetes."
    fake = FakeGemini(outreach=[bad, good_drafts()])
    j = make_client(fake).post("/api/outreach", json=body()).json()
    assert j["source"] == "ai" and fake.count("P5") == 2
    assert "New number in the email body" in fake.prompts("P5")[1] and "9" in fake.prompts("P5")[1]


def test_two_bad_drafts_fall_back_to_the_honest_template():
    bad = good_drafts()
    bad["linkedinNote"] = "x" * (LINKEDIN_NOTE_MAX + 1)
    fake = FakeGemini(outreach=[bad, bad])
    j = make_client(fake).post("/api/outreach", json=body()).json()
    assert j["source"] == "template" and j["guard"]["ok"] is False
    assert any("LinkedIn note" in v for v in j["guard"]["violations"])
    assert len(j["linkedinNote"]) <= LINKEDIN_NOTE_MAX
    assert "Hi Dana" in j["referralEmail"]["body"] and "Acme" in j["referralEmail"]["subject"]


def test_route_validates_input_and_never_echoes_it():
    r = make_client(FakeGemini()).post("/api/outreach", json={"resume": STRONG})
    assert r.status_code == 422 and "Northwind" not in r.text


def test_guard_allows_numbers_from_the_resume_jd_and_job_id():
    resume, jd = Resume.model_validate(STRONG), JD.model_validate(JD_DATA)
    out = Outreach.model_validate(good_drafts())
    assert check_outreach(resume, jd, out) == []
    out.linkedinMessage += " Job ID 77123."
    assert check_outreach(resume, jd, out, "77123") == []
    assert check_outreach(resume, jd, out)  # without the job id it is a new number


def test_guard_flags_empty_fields():
    resume, jd = Resume.model_validate(STRONG), JD.model_validate(JD_DATA)
    v = check_outreach(resume, jd, Outreach(referralEmail=EmailDraft(subject="", body="")))
    assert len([x for x in v if "empty" in x]) == 4


def test_template_is_honest_and_uses_placeholders():
    resume, jd = Resume.model_validate(STRONG), JD.model_validate(JD_DATA)
    t = template_outreach(resume, jd)
    assert check_outreach(resume, jd, t) == []
    assert "[Referrer name]" in t.referralEmail.body and "[Job link]" in t.referralEmail.body
    assert "[Company]" in t.referralEmail.subject
    assert len(t.linkedinNote) <= LINKEDIN_NOTE_MAX
    assert t.referralEmail.body.rstrip().endswith("Priya")


def test_template_note_drops_skills_to_fit_the_limit():
    resume, jd = Resume.model_validate(STRONG), JD.model_validate(JD_DATA)
    jd.title = "Very Long Role Title " * 8
    t = template_outreach(resume, jd, company="Acme")
    assert len(t.linkedinNote) <= LINKEDIN_NOTE_MAX


def test_matched_skills_prefers_jd_must_haves():
    resume, jd = Resume.model_validate(STRONG), JD.model_validate(JD_DATA)
    assert matched_skills(resume, jd) == ["Python", "AWS", "Docker"]
