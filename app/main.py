"""FastAPI app: REST API for assistants and experiments, plus a small web UI for consultants."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .assistants import AssistantConfig, ConfigError, load_all
from .config import Settings
from .experiments import load_experiment, run_experiment, write_reports
from .export import setup_sheet
from .feedback import FeedbackEntry, FeedbackStore
from .knowledge import KnowledgeBase
from .providers import Provider, ProviderError, build_provider
from .service import run_assistant

STATIC_DIR = Path(__file__).parent / "static"


class Studio:
    """Holds loaded configuration so routes stay small and tests can swap the provider."""

    def __init__(self, settings: Settings, provider: Provider | None = None):
        self.settings = settings
        self.assistants: dict[str, AssistantConfig] = load_all(settings.assistants_dir, settings.knowledge_dir)
        self.knowledge = KnowledgeBase(settings.knowledge_dir)
        self.provider = provider or build_provider(settings)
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


@app.exception_handler(ConfigError)
async def _config_error(_: Request, exc: ConfigError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health(studio: Studio = Depends(get_studio)) -> dict:
    return {"status": "ok", "provider": studio.provider.name, "assistants": len(studio.assistants)}


@app.get("/api/assistants")
def list_assistants(studio: Studio = Depends(get_studio)) -> list[dict]:
    return [
        {
            "id": a.id,
            "name": a.name,
            "description": a.description,
            "conversation_starters": a.conversation_starters,
            "output_format": a.output.format,
        }
        for a in studio.assistants.values()
    ]


@app.get("/api/assistants/{assistant_id}")
def get_assistant(assistant_id: str, studio: Studio = Depends(get_studio)) -> dict:
    return studio.get(assistant_id).model_dump()


@app.post("/api/assistants/{assistant_id}/chat")
def chat(assistant_id: str, body: ChatRequest, studio: Studio = Depends(get_studio)) -> dict:
    config = studio.get(assistant_id)
    try:
        reply = run_assistant(
            config, body.message, studio.provider, studio.knowledge, history=[t.model_dump() for t in body.history]
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return reply.to_dict()


@app.get("/api/assistants/{assistant_id}/export", response_class=PlainTextResponse)
def export(assistant_id: str, studio: Studio = Depends(get_studio)) -> str:
    return setup_sheet(studio.get(assistant_id))


class FeedbackRequest(BaseModel):
    rating: str = Field(pattern="^(up|down)$")
    message: str = Field(min_length=1, max_length=20000)
    reply: str = Field(max_length=40000)
    comment: str = Field(default="", max_length=1000)


@app.post("/api/assistants/{assistant_id}/feedback", status_code=201)
def add_feedback(assistant_id: str, body: FeedbackRequest, studio: Studio = Depends(get_studio)) -> dict:
    studio.get(assistant_id)
    entry = studio.feedback.add(FeedbackEntry(assistant_id=assistant_id, **body.model_dump()))
    return entry.model_dump()


@app.get("/api/feedback/summary")
def feedback_summary(studio: Studio = Depends(get_studio)) -> list[dict]:
    return studio.feedback.summary()


@app.get("/api/assistants/{assistant_id}/feedback/cases", response_class=PlainTextResponse)
def feedback_cases(assistant_id: str, studio: Studio = Depends(get_studio)) -> str:
    studio.get(assistant_id)
    return studio.feedback.draft_cases(assistant_id)


@app.get("/api/experiments")
def list_experiments(studio: Studio = Depends(get_studio)) -> list[str]:
    return sorted(p.stem for p in studio.settings.experiments_dir.glob("*.yaml"))


@app.post("/api/experiments/{name}/run")
def run_named_experiment(name: str, studio: Studio = Depends(get_studio)) -> dict:
    path = studio.settings.experiments_dir / f"{name}.yaml"
    if not name.replace("-", "").replace("_", "").isalnum() or not path.is_file():
        raise HTTPException(404, f"Unknown experiment '{name}'")
    result = run_experiment(load_experiment(path), studio.assistants, studio.provider, studio.knowledge)
    csv_path, md_path = write_reports(result, studio.settings.reports_dir)
    return {**result, "reports": [csv_path.name, md_path.name]}
