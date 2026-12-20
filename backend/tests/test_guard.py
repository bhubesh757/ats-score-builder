import copy

from app.guard import check_fabrication, extract_numbers
from app.schemas import KeywordSyn, Resume


def clone(r: Resume) -> Resume:
    return r.model_copy(deep=True)


def msgs(r) -> str:
    return " ".join(r.violations)


class TestExtractNumbers:
    def test_percent_forms_equal(self):
        assert extract_numbers("28 %") == extract_numbers("28%") == ["28"]

    def test_k_and_comma(self):
        assert extract_numbers("12k") == extract_numbers("12,000") == ["12000"]

    def test_decimals_and_multipliers(self):
        assert extract_numbers("1.5M users, 2.25 hours") == ["1500000", "2.25"]

    def test_money_and_plus(self):
        assert extract_numbers("saved $3M across 30+ teams") == ["3000000", "30"]

    def test_digits_inside_words_are_not_numbers(self):
        for word in ["K8s", "S3", "EC2", "Python3", "OAuth2", "H264", "i18n"]:
            assert extract_numbers(f"Used {word} daily") == [], word

    def test_standalone_next_to_such_words(self):
        assert extract_numbers("K8s cluster of 12 nodes on EC2") == ["12"]


class TestBlocksInventedContent:
    def test_new_number(self, strong):
        out = clone(strong)
        out.experience[0].bullets[0] = out.experience[0].bullets[0].replace("35%", "40%")
        r = check_fabrication(strong, out)
        assert not r.ok and "New number" in msgs(r) and "40" in msgs(r)

    def test_new_employer_keeps_original_casing(self, strong):
        out = clone(strong)
        out.experience[1].company = "Globex Corporation"
        r = check_fabrication(strong, out)
        assert not r.ok
        assert 'New employer not in the original resume: "Globex Corporation"' in r.violations
        assert 'Original employer missing from the rewrite: "Brightpath Systems"' in r.violations
        assert "globex corporation" not in msgs(r)

    def test_new_job(self, strong):
        out = clone(strong)
        out.experience.append(copy.deepcopy(out.experience[0]).model_copy(
            update={"title": "Staff Engineer", "company": "Initech", "start": "Jan 2010", "end": "Dec 2011", "bullets": []}))
        r = check_fabrication(strong, out)
        assert not r.ok and any(k in msgs(r) for k in ("employer", "job title", "date"))

    def test_changed_dates(self, strong):
        out = clone(strong)
        out.experience[0].start = "Jan 2019"
        r = check_fabrication(strong, out)
        assert not r.ok and "date" in msgs(r)

    def test_new_degree(self, strong):
        out = clone(strong)
        out.education[0].degree = "M.Tech Computer Science"
        assert "degree" in msgs(check_fabrication(strong, out))

    def test_new_certification_original_casing(self, strong):
        out = clone(strong)
        out.certifications.append("PMP")
        r = check_fabrication(strong, out)
        assert not r.ok and 'certification not in the original resume: "PMP"' in msgs(r)

    def test_unticked_skill_then_ticked(self, strong):
        out = clone(strong)
        out.skills[0].items.append("Rust")
        r = check_fabrication(strong, out, [])
        assert not r.ok and 'Skill not in the original resume or the confirmed list: "Rust"' in msgs(r)
        assert check_fabrication(strong, out, ["Rust"]).ok

    def test_contact_changed(self, strong):
        out = clone(strong)
        out.email = "other@example.com"
        assert 'Contact field "email" was changed.' in check_fabrication(strong, out).violations


class TestAllowsHonestRewrites:
    def test_reorder(self, strong):
        out = clone(strong)
        out.experience[0].bullets.reverse()
        out.skills.reverse()
        for g in out.skills:
            g.items.reverse()
        assert check_fabrication(strong, out).ok

    def test_rephrase_keeps_numbers(self, strong):
        out = clone(strong)
        out.experience[0].bullets[2] = "Coached four engineers via code reviews and design documents"
        out.experience[0].bullets[0] = "Drove the move of 14 monolith endpoints onto Python microservices on AWS, lowering p95 latency 35%"
        assert check_fabrication(strong, out).ok

    def test_skill_already_in_project_stack(self, strong):
        out = clone(strong)
        out.skills[0].items.append("Go")
        assert check_fabrication(strong, out).ok

    def test_synonym(self, strong):
        out = clone(strong)
        out.skills[2].items = ["Postgres"]
        assert check_fabrication(strong, out, [], [KeywordSyn(term="PostgreSQL", synonyms=["Postgres"])]).ok

    def test_28_percent_spacing(self, strong):
        original = clone(strong)
        original.experience[1].bullets[0] = "Improved throughput by 28%"
        out = clone(original)
        out.experience[1].bullets[0] = "Improved throughput by 28 %"
        assert check_fabrication(original, out).ok

    def test_12k_vs_12000(self, strong):
        original = clone(strong)
        original.experience[1].bullets[0] = "Served 12,000 requests per day"
        out = clone(original)
        out.experience[1].bullets[0] = "Served 12k requests per day"
        assert check_fabrication(original, out).ok

    def test_k8s_synonym_of_kubernetes_is_allowed(self, strong):
        """Regression: the digit in K8s used to be read as a new number."""
        original = clone(strong)
        original.summary = "Backend engineer with several years building Python services on AWS."
        original.experience[0].bullets = [b for b in original.experience[0].bullets]
        out = clone(original)
        out.skills[1].items = ["AWS", "Docker", "K8s", "Terraform"]
        r = check_fabrication(original, out, [], [KeywordSyn(term="Kubernetes", synonyms=["K8s"])])
        assert r.ok, r.violations

    def test_s3_and_ec2_in_rewritten_bullet_are_not_numbers(self, strong):
        out = clone(strong)
        out.experience[1].bullets[0] = "Built REST APIs in Node.js on EC2 and S3 serving 2 million requests per day"
        assert not any("New number" in v for v in check_fabrication(strong, out).violations)
