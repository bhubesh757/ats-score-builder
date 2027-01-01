"""Definitions of user-built plugins and their validation (FLOW-SPEC 4). A definition is data: nothing is executed."""
from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import unquote_plus, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .. import pathlang, template
from ..netguard import host_problem
from ..schema import schema_issues

TEMPLATES = ("http_json", "rss", "rule", "ai", "webhook", "mcp")
JOB_FIELDS = ("title", "company", "location", "jdText", "salary", "url", "sources", "score", "decision", "postedAt")
FORBIDDEN_HEADERS = {"host", "content-length", "cookie", "transfer-encoding"}
HOST = re.compile(r"^(?:\*\.(?:[a-z0-9-]+\.)+[a-z0-9-]+|(?:[a-z0-9-]+\.)*[a-z0-9-]+)$")
Issue = tuple[str, str]
# Names whose value is a credential: key, token or secret as a word, apikey, or anything with token or secret.
SENSITIVE = re.compile(r"(?:^|[^a-z0-9])keys?(?:$|[^a-z0-9])|api[_-]?key|token|secret")
AUTH_SCHEME = re.compile(r"^(?:Bearer|Basic|Token|ApiKey)\s+", re.I)


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SecretDecl(_M):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=80)
    required: bool = True


class Definition(_M):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field("", max_length=300)
    configSchema: dict = {"type": "object", "properties": {}}
    secrets: list[SecretDecl] = Field(default=[], max_length=10)
    allowedHosts: list[str] = Field(default=[], max_length=20)
    spec: dict

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if not v.strip():
            raise ValueError("is required")
        return v.strip()


class TemplateField(_M):
    template: str = Field(min_length=1, max_length=500)



class FieldMap(_M):
    title: Any
    url: Any
    company: Any = None
    location: Any = None
    description: Any = None
    postedAt: Any = None
    salary: Any = None
    externalId: Any = None

    @field_validator("*", mode="before")
    @classmethod
    def _field(cls, v):
        if v is None or (isinstance(v, str) and v.strip()):
            return v
        if isinstance(v, dict) and set(v) == {"template"} and isinstance(v["template"], str) and v["template"]:
            return TemplateField(**v)
        raise ValueError('must be a path or {"template": "..."}')

    @field_validator("title", "url")
    @classmethod
    def _required(cls, v):
        if v is None:
            raise ValueError("is required")
        return v


class PartialFieldMap(FieldMap):
    title: Any = None
    url: Any = None

    @field_validator("title", "url")
    @classmethod
    def _required(cls, v):
        return v


class Pagination(_M):
    type: Literal["none", "page", "cursor"] = "none"
    param: str = Field("", max_length=60)
    start: int = Field(1, ge=0, le=10_000)
    nextPath: str = ""
    maxPages: int = Field(1, ge=1, le=10)


class HttpJsonSpec(_M):
    method: Literal["GET", "POST"] = "GET"
    url: str = Field(min_length=1, max_length=2000)
    query: dict[str, str] = {}
    headers: dict[str, str] = {}
    body: Any = None
    items: str = Field(min_length=1)
    fields: FieldMap
    pagination: Pagination = Pagination()
    maxItems: int = Field(200, ge=1, le=1000)
    minIntervalSeconds: int = Field(0, ge=0, le=86_400)


class TitleSplit(_M):
    separator: str = Field(min_length=1, max_length=10)
    company: Literal["before", "after"]


class RssSpec(_M):
    url: str = Field(min_length=1, max_length=2000)
    fields: PartialFieldMap | None = None
    titleSplit: TitleSplit | None = None
    maxItems: int = Field(200, ge=1, le=1000)


class RuleSpec(_M):
    when: dict
    action: Literal["reject", "keep", "flag", "tag"]
    label: str = Field(min_length=1, max_length=60)


class AiSpec(_M):
    prompt: str = Field(min_length=1, max_length=4000)
    output: Literal["label", "score", "tags"]
    labels: list[str] = Field(default=[], max_length=10)
    rejectLabels: list[str] = []
    minScore: int | None = Field(None, ge=0, le=100)
    rejectTags: list[str] = Field(default=[], max_length=20)
    maxCalls: int = Field(20, ge=1, le=100)


class WebhookSpec(_M):
    url: str = Field(min_length=1, max_length=2000)
    headers: dict[str, str] = {}
    body: Any
    mode: Literal["per_job", "batch"] = "per_job"
    onlyDecisions: list[Literal["match", "review"]] = Field(default=["match"], min_length=1)
    maxPerRun: int = Field(10, ge=1, le=50)


class McpStep(_M):
    resultPath: str = Field(min_length=1)
    rejectWhen: list[str] = []
    maxCalls: int = Field(20, ge=1, le=50)


class McpSpec(_M):
    url: str = Field(min_length=1, max_length=2000)
    headers: dict[str, str] = {}
    tool: str = Field(min_length=1, max_length=200)
    arguments: Any = {}
    mode: Literal["source", "step"] = "source"
    items: str = ""
    fields: FieldMap | None = None
    step: McpStep | None = None


SPECS: dict[str, type[_M]] = {"http_json": HttpJsonSpec, "rss": RssSpec, "rule": RuleSpec, "ai": AiSpec,
                              "webhook": WebhookSpec, "mcp": McpSpec}


def kind_of(template_id: str, spec: dict) -> str:
    if template_id == "mcp":
        return "step" if spec.get("mode") == "step" else "source"
    return {"http_json": "source", "rss": "source", "rule": "step", "ai": "step", "webhook": "output"}[template_id]


def literal_host(url: str) -> str:
    if template.EXACT_SECRET.match(url):
        return ""
    try:
        return (urlsplit(template.split_url(url)[0]).hostname or "").lower()
    except ValueError:
        return ""


def network(defn: Definition) -> list[str]:
    host = literal_host(str(defn.spec.get("url") or ""))
    return list(dict.fromkeys([h for h in (host, *(h.lower() for h in defn.allowedHosts)) if h]))


def _model_issues(e: ValidationError, prefix: str) -> list[Issue]:
    out = []
    for err in e.errors():
        path = ".".join([*([prefix] if prefix else []), *(str(x) for x in err["loc"])])
        out.append((path or "definition", err["msg"].removeprefix("Value error, ")))
    return out


class _Checker:
    def __init__(self, defn: Definition):
        self.defn = defn
        props = defn.configSchema.get("properties")
        self.config = set(props) if isinstance(props, dict) else set()
        self.secrets = {s.name for s in defn.secrets}
        self.issues: list[Issue] = []

    def add(self, path: str, message: str) -> None:
        self.issues.append((path, message))

    def templated(self, path: str, node: Any, allowed: set[str]) -> None:
        try:
            names = template.names(node)
        except template.TemplateError as e:
            return self.add(path, str(e))
        for name in names:
            ns, _, key = name.partition(".")
            known = ns in allowed and (
                (ns == "config" and key in self.config) or (ns == "secrets" and key in self.secrets)
                or (ns == "job" and key in JOB_FIELDS) or (ns == "item" and bool(key))
                or (ns in ("jobs", "since", "sinceEpoch", "page", "cursor") and not key))
            if not known:
                self.add(path, f"unknown placeholder {{{{{name}}}}}")

    def url(self, path: str, url: str, allowed: set[str]) -> None:
        self.templated(path, url, allowed)
        if template.EXACT_SECRET.match(url):
            if not self.defn.allowedHosts:
                self.add("allowedHosts", "list the hosts this secret link may point to")
            return
        head = template.split_url(url)[0]
        if not re.match(r"^https?://[^/]", head):
            self.add(path, "must be an https link")
        elif "{{" in head:
            self.add(path, "placeholders are not allowed in the scheme, host or port")
        elif "@" in head or not literal_host(url):
            self.add(path, "must be a plain host, without a user name")

    def headers(self, headers: dict[str, str], allowed: set[str]) -> None:
        for name, value in headers.items():
            path = f"spec.headers.{name}"
            if not re.match(r"^[A-Za-z0-9_-]+$", name) or name.lower() in FORBIDDEN_HEADERS:
                self.add(path, "this header cannot be set")
            if "\r" in value or "\n" in value:
                self.add(path, "must be one line")
            self.templated(path, value, allowed)

    def path(self, at: str, value: str) -> None:
        try:
            pathlang.parse(value)
        except pathlang.PathError as e:
            self.add(at, str(e))

    def fields(self, fields: FieldMap | None) -> None:
        for name, value in (fields or {}):
            if isinstance(value, TemplateField):
                self.templated(f"spec.fields.{name}", value.template, {"item", "config"})
            elif value is not None:
                self.path(f"spec.fields.{name}", value)

    def rule(self, node: Any, at: str, depth: int, leaves: list[int]) -> None:
        if depth > 4:
            return self.add(at, "rules may be nested at most 4 deep")
        if not isinstance(node, dict):
            return self.add(at, "must be a rule")
        for group in ("all", "any"):
            if group in node:
                if set(node) != {group} or not isinstance(node[group], list) or not node[group]:
                    return self.add(f"{at}.{group}", "needs at least one rule")
                for n, child in enumerate(node[group]):
                    self.rule(child, f"{at}.{group}.{n}", depth + 1, leaves)
                return
        if "not" in node:
            if set(node) != {"not"}:
                return self.add(f"{at}.not", "takes exactly one rule")
            return self.rule(node["not"], f"{at}.not", depth + 1, leaves)
        leaves[0] += 1
        if leaves[0] == 31:
            return self.add(at, "at most 30 conditions")
        if set(node) - {"field", "op", "value"}:
            return self.add(at, "has unknown keys")
        field, op, value = node.get("field"), node.get("op"), node.get("value")
        if field in ("title", "company", "location", "jdText", "salary") and op in ("contains", "notContains", "regex"):
            values = value if isinstance(value, list) else [value]
            if not values or not all(isinstance(v, str) and v.strip() for v in values):
                return self.add(f"{at}.value", "is required")
            self.templated(f"{at}.value", values, {"config"})
            if op == "regex":
                for v in values:
                    if len(v) > 200:
                        self.add(f"{at}.value", "a pattern may be at most 200 characters")
                    elif not template.PLACEHOLDER.search(v):
                        try:
                            re.compile(v)
                        except re.error:
                            self.add(f"{at}.value", "is not a valid regular expression")
        elif field in ("score", "minExperience", "ageDays", "salaryAnnual") and op in ("gt", "gte", "lt", "lte", "eq"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                self.add(f"{at}.value", "must be a number")
        elif field == "location" and op == "isRemote":
            return
        elif field == "location" and op == "inLocations":
            if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
                return self.add(f"{at}.value", "needs a list of locations")
            self.templated(f"{at}.value", value, {"config"})
        else:
            self.add(at, "choose a field and a condition that fit together")

    def spec(self, template_id: str, spec: Any) -> None:
        request = {"config", "secrets", "since", "sinceEpoch"}
        if template_id == "http_json":
            allowed = request | {"page", "cursor"}
            self.url("spec.url", spec.url, allowed)
            for k, v in spec.query.items():
                self.templated(f"spec.query.{k}", v, allowed)
            self.headers(spec.headers, allowed)
            self.templated("spec.body", spec.body, allowed)
            self.path("spec.items", spec.items)
            self.fields(spec.fields)
            if spec.pagination.type == "cursor":
                self.path("spec.pagination.nextPath", spec.pagination.nextPath)
        elif template_id == "rss":
            self.url("spec.url", spec.url, request)
            self.fields(spec.fields)
        elif template_id == "rule":
            self.rule(spec.when, "spec.when", 1, [0])
        elif template_id == "ai":
            self.templated("spec.prompt", spec.prompt, {"job", "config"})
            if spec.output == "label" and len(spec.labels) < 2:
                self.add("spec.labels", "give 2 to 10 labels")
            if set(spec.rejectLabels) - set(spec.labels):
                self.add("spec.rejectLabels", "must be among the labels")
        elif template_id == "webhook":
            self.url("spec.url", spec.url, {"config", "secrets"})
            self.headers(spec.headers, {"config", "secrets"})
            self.templated("spec.body", spec.body,
                           {"config", "secrets", "jobs" if spec.mode == "batch" else "job"})
        else:
            self.url("spec.url", spec.url, {"config", "secrets"})
            self.headers(spec.headers, {"config", "secrets"})
            self.templated("spec.arguments", spec.arguments, request | ({"job"} if spec.mode == "step" else set()))
            if spec.mode == "source":
                self.path("spec.items", spec.items)
                if spec.fields is None:
                    self.add("spec.fields", "is required")
                self.fields(spec.fields)
            elif spec.step is None:
                self.add("spec.step", "is required")
            else:
                self.path("spec.step.resultPath", spec.step.resultPath)


def _literal_credential(name: str, value: str) -> bool:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()  # apiKey -> api_key
    if not (words in ("authorization", "cookie") or SENSITIVE.search(words)):
        return False
    if words == "authorization":
        value = AUTH_SCHEME.sub("", value)
    # A saved secret, or a paging value filled in while running (pageToken={{cursor}}).
    return not (value in ("", "{{cursor}}", "{{page}}") or template.EXACT_SECRET.match(value))


def credential_issues(spec: dict) -> list[Issue]:
    """Credentials typed into a definition: it is stored, shown and exported as plain text.
    Checked when a definition comes in, not in validate(), so plugins saved earlier keep loading."""
    message = "do not type keys or tokens here: save it as a secret and use {{secrets.name}}"
    out = []
    for part in ("headers", "query"):
        values = spec.get(part)
        for name, value in (values.items() if isinstance(values, dict) else []):
            if isinstance(value, str) and _literal_credential(name, value):
                out.append((f"spec.{part}.{name}", message))
    url = str(spec.get("url") or "")
    for pair in url.partition("#")[0].partition("?")[2].split("&"):
        name, _, value = pair.partition("=")
        if _literal_credential(unquote_plus(name), value):
            out.append(("spec.url", message))
    return out


def network_issues(definition: dict, *, allow_private: bool = False, allow_http: bool = False) -> list[Issue]:
    """What the network guard would refuse, as far as the text shows it (no DNS)."""
    out: list[Issue] = []
    spec = definition.get("spec")
    url = spec.get("url") if isinstance(spec, dict) else None
    if isinstance(url, str) and not template.EXACT_SECRET.match(url):
        try:
            parts = urlsplit(template.split_url(url)[0])
            scheme, host, port = parts.scheme, parts.hostname or "", parts.port
        except ValueError:
            scheme, host, port = "", "", None
            out.append(("spec.url", "is not a valid link"))
        if scheme == "http" and not allow_http:
            out.append(("spec.url", "only https links are allowed"))
        if not allow_private and "{{" not in host:
            if port not in (None, 443 if scheme == "https" else 80):
                out.append(("spec.url", f"port {port} is not allowed"))
            if problem := host_problem(host):
                out.append(("spec.url", problem))
    allowed = definition.get("allowedHosts")
    if not allow_private and isinstance(allowed, list):
        for n, name in enumerate(allowed):
            if isinstance(name, str) and (problem := host_problem(name.removeprefix("*."))):
                out.append((f"allowedHosts.{n}", problem))
    return out


def validate(template_id: str, definition: dict) -> tuple[list[Issue], Definition | None, Any]:
    """(issues, definition, spec). The last two are None when there are issues."""
    issues: list[Issue] = []
    try:
        defn = Definition.model_validate(definition)
    except ValidationError as e:
        issues = _model_issues(e, "")
        # Check what can still be checked, so one missing name does not hide every other problem.
        safe = {k: v for k, v in definition.items() if k in Definition.model_fields
                and k not in {str(err["loc"][0]) for err in e.errors() if err["loc"]}}
        safe.setdefault("name", "x")
        safe.setdefault("spec", {})
        try:
            defn = Definition.model_validate(safe)
        except ValidationError:
            return issues, None, None
    check = _Checker(defn)
    check.issues += schema_issues(defn.configSchema)
    names = [s.name for s in defn.secrets]
    if len(set(names)) != len(names):
        check.add("secrets", "secret names must be different")
    for n, host in enumerate(defn.allowedHosts):
        if not HOST.match(host.lower()):
            check.add(f"allowedHosts.{n}", "must be a host name such as api.example.com or *.example.com")
    spec = None
    try:
        spec = SPECS[template_id].model_validate(defn.spec)
    except ValidationError as e:
        check.issues += _model_issues(e, "spec")
    if spec is not None:
        check.spec(template_id, spec)
    issues += check.issues
    return (issues, None, None) if issues else ([], defn, spec)
