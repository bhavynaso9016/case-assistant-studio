"""FastAPI app: REST API for assistants, skills and experiments, plus a small web UI for colleagues."""

from __future__ import annotations

from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .assistants import AssistantConfig, ConfigError, load_all, load_skills
from .claims import ASSISTANT_ID as CLAIMS_ASSISTANT
from .claims import ClaimDesk
from .config import Settings
from .errors import DataError
from .experiments import load_experiment, run_experiment, write_reports
from .export import setup_sheet, user_guide
from .feedback import FeedbackEntry, FeedbackStore
from .followups import FollowUps, brief_to_docx, brief_to_markdown, export_xlsx, meeting_brief
from .guardrails import AuditLog, GuardrailError, load_policy, mask_personal_data
from .hotline import ASSISTANT_ID as HOTLINE_ASSISTANT
from .hotline import Hotline
from .knowledge import KnowledgeBase
from .providers import Provider, ProviderError, build_provider
from .service import Runtime, run_assistant

STATIC_DIR = Path(__file__).parent / "static"


class Studio:
    """Holds loaded configuration so routes stay small and tests can swap the provider."""

    def __init__(self, settings: Settings, provider: Provider | None = None):
        self.settings = settings
        self.skills = load_skills(settings.skills_dir, settings.knowledge_dir)
        self.assistants: dict[str, AssistantConfig] = load_all(
            settings.assistants_dir, settings.knowledge_dir, self.skills
        )
        self.policy = load_policy(settings.policy_file)
        self.audit = AuditLog(settings.reports_dir / "audit.jsonl")
        self.runtime = Runtime(
            knowledge=KnowledgeBase(settings.knowledge_dir), skills=self.skills, data_dir=settings.data_dir,
            policy=self.policy, audit=self.audit,
        )
        self.provider = provider or build_provider(settings)
        self.hotline = Hotline(settings.data_dir, settings.reports_dir / "hotline_gaps.jsonl", settings.today)
        self.claims = ClaimDesk(settings.data_dir)
        self.followups = FollowUps(settings.data_dir)
        self.feedback = FeedbackStore(settings.reports_dir / "feedback.jsonl")

    def get(self, assistant_id: str) -> AssistantConfig:
        if assistant_id not in self.assistants:
            raise HTTPException(404, f"Unknown assistant '{assistant_id}'")
        return self.assistants[assistant_id]


@lru_cache
def get_studio() -> Studio:
    return Studio(Settings.from_env())


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=20000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    history: list[Turn] = Field(default_factory=list, max_length=20)


app = FastAPI(title="Case Assistant Studio", version=__version__)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(ProviderError)
async def _provider_error(_: Request, exc: ProviderError) -> JSONResponse:
    return JSONResponse(
        status_code=503 if exc.retryable else 502,
        content={"detail": str(exc), "hint": exc.hint, "retryable": exc.retryable},
    )


@app.exception_handler(GuardrailError)
async def _guardrail_error(_: Request, exc: GuardrailError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc), "hint": exc.hint, "blocked": True})


@app.exception_handler(ConfigError)
async def _config_error(_: Request, exc: ConfigError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(DataError)
async def _data_error(_: Request, exc: DataError) -> JSONResponse:
    return JSONResponse(status_code=404 if exc.not_found else 422, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health(studio: Studio = Depends(get_studio)) -> dict:
    return {
        "status": "ok",
        "provider": studio.provider.name,
        "assistants": len(studio.assistants),
        "skills": len(studio.skills),
        "masking": studio.policy.mask_personal_data,
    }


@app.get("/api/assistants")
def list_assistants(studio: Studio = Depends(get_studio)) -> list[dict]:
    return [
        {
            "id": a.id,
            "name": a.name,
            "description": a.description,
            "department": a.department,
            "conversation_starters": a.conversation_starters,
            "skills": a.skills,
            "agent": any(studio.skills[s].tools for s in a.skills),
            "output_format": a.output.format,
        }
        for a in studio.assistants.values()
    ]


@app.get("/api/skills")
def list_skills(studio: Studio = Depends(get_studio)) -> list[dict]:
    return [
        {**s.model_dump(), "used_by": [a.id for a in studio.assistants.values() if s.id in a.skills]}
        for s in studio.skills.values()
    ]


@app.get("/api/assistants/{assistant_id}")
def get_assistant(assistant_id: str, studio: Studio = Depends(get_studio)) -> dict:
    return studio.get(assistant_id).model_dump()


@app.post("/api/assistants/{assistant_id}/chat")
def chat(assistant_id: str, body: ChatRequest, studio: Studio = Depends(get_studio)) -> dict:
    config = studio.get(assistant_id)
    history = [t.model_dump() for t in body.history]
    return run_assistant(config, body.message, studio.provider, studio.runtime, history=history).to_dict()


@app.get("/api/assistants/{assistant_id}/export", response_class=PlainTextResponse)
def export(assistant_id: str, studio: Studio = Depends(get_studio)) -> str:
    return setup_sheet(studio.get(assistant_id), studio.skills)


@app.get("/api/assistants/{assistant_id}/guide", response_class=PlainTextResponse)
def guide(assistant_id: str, studio: Studio = Depends(get_studio)) -> str:
    return user_guide(studio.get(assistant_id), studio.skills, studio.policy)


class FeedbackRequest(BaseModel):
    rating: str = Field(pattern="^(up|down)$")
    message: str = Field(min_length=1, max_length=20000)
    reply: str = Field(max_length=40000)
    comment: str = Field(default="", max_length=1000)


@app.post("/api/assistants/{assistant_id}/feedback", status_code=201)
def add_feedback(assistant_id: str, body: FeedbackRequest, studio: Studio = Depends(get_studio)) -> dict:
    studio.get(assistant_id)
    data = body.model_dump()
    if studio.policy.mask_personal_data:  # feedback is kept for later tests, so store it without personal data
        data = {k: mask_personal_data(v).text if k != "rating" else v for k, v in data.items()}
    entry = studio.feedback.add(FeedbackEntry(assistant_id=assistant_id, **data))
    return entry.model_dump()


@app.get("/api/feedback/summary")
def feedback_summary(studio: Studio = Depends(get_studio)) -> list[dict]:
    return studio.feedback.summary()


@app.get("/api/assistants/{assistant_id}/feedback/cases", response_class=PlainTextResponse)
def feedback_cases(assistant_id: str, studio: Studio = Depends(get_studio)) -> str:
    studio.get(assistant_id)
    return studio.feedback.draft_cases(assistant_id)


@app.get("/api/audit")
def audit(limit: int = 50, studio: Studio = Depends(get_studio)) -> list[dict]:
    return studio.audit.read(max(1, min(limit, 500)))


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.post("/api/hotline/search")
def hotline_search(body: Question, studio: Studio = Depends(get_studio)) -> dict:
    return studio.hotline.answer(body.question, studio.get(HOTLINE_ASSISTANT), studio.provider,
                                 studio.runtime).to_dict()


@app.get("/api/hotline/gaps")
def hotline_gaps(studio: Studio = Depends(get_studio)) -> list[dict]:
    return studio.hotline.gaps()


class ClaimText(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    claim_id: str = Field(default="", max_length=20)


@app.get("/api/claims")
def list_claims(studio: Studio = Depends(get_studio)) -> list[dict]:
    return studio.claims.list()


@app.get("/api/claims/{claim_id}", response_class=PlainTextResponse)
def claim_text(claim_id: str, studio: Studio = Depends(get_studio)) -> str:
    return studio.claims.text(claim_id)


@app.post("/api/claims/process")
def process_claim(body: ClaimText, studio: Studio = Depends(get_studio)) -> dict:
    return studio.claims.process(body.text, body.claim_id, studio.settings.today, studio.get(CLAIMS_ASSISTANT),
                                 studio.provider, studio.runtime).to_dict()


class NewFollowUp(BaseModel):
    text: str = Field(min_length=3, max_length=300)
    source: str = Field(min_length=3, max_length=200)
    owner: str = Field(default="", max_length=80)
    due: str = Field(default="", max_length=10)
    kind: str = Field(default="offen", max_length=20)


class CloseNote(BaseModel):
    note: str = Field(min_length=1, max_length=300)


@app.get("/api/followups")
def list_followups(studio: Studio = Depends(get_studio)) -> list[dict]:
    studio.followups.sync()
    return studio.followups.overview(studio.settings.today)


@app.post("/api/followups", status_code=201)
def add_followup(body: NewFollowUp, studio: Studio = Depends(get_studio)) -> dict:
    return {"added": studio.followups.add(**body.model_dump())}


@app.post("/api/followups/{item_id}/close")
def close_followup(item_id: int, body: CloseNote, studio: Studio = Depends(get_studio)) -> dict:
    return asdict(studio.followups.close(item_id, body.note, studio.settings.today))


@app.get("/api/followups/brief")
def brief(studio: Studio = Depends(get_studio)) -> dict:
    studio.followups.sync()
    content = meeting_brief(studio.followups, studio.settings.today)
    return {**content, "markdown": brief_to_markdown(content)}


@app.get("/api/followups/brief.docx")
def brief_docx(studio: Studio = Depends(get_studio)) -> FileResponse:
    path = studio.settings.reports_dir / "besprechung.docx"
    brief_to_docx(meeting_brief(studio.followups, studio.settings.today), path)
    return FileResponse(path, filename=path.name)


@app.get("/api/followups/list.xlsx")
def followups_xlsx(studio: Studio = Depends(get_studio)) -> FileResponse:
    path = studio.settings.reports_dir / "wiedervorlage.xlsx"
    export_xlsx(studio.followups, studio.settings.today, path)
    return FileResponse(path, filename=path.name)


@app.get("/api/experiments")
def list_experiments(studio: Studio = Depends(get_studio)) -> list[str]:
    return sorted(p.stem for p in studio.settings.experiments_dir.glob("*.yaml"))


@app.post("/api/experiments/{name}/run")
def run_named_experiment(name: str, studio: Studio = Depends(get_studio)) -> dict:
    path = studio.settings.experiments_dir / f"{name}.yaml"
    if not name.replace("-", "").replace("_", "").isalnum() or not path.is_file():
        raise HTTPException(404, f"Unknown experiment '{name}'")
    result = run_experiment(load_experiment(path), studio.assistants, studio.provider, studio.runtime)
    csv_path, md_path = write_reports(result, studio.settings.reports_dir)
    return {**result, "reports": [csv_path.name, md_path.name]}
