import hashlib
import logging
import re
import shutil
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from app.api.schemas import CreateRepository, QueryRequest, RepositoryOut, SearchRequest
from app.api.security import rate_limited, require_api_key
from app.graph.node_id import node_id
from app.ingestion.git_source import GitSourceError, clone_or_update, repo_name_from_url, validate_git_url
from app.llm.provider import LLMUnavailableError
from app.rag.pipeline import RagPipeline

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])

def services_of(request: Request):
    return request.app.state.services

def repository_or_404(services, repo_id: int):
    repo = services.store.get_repository(repo_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")
    return repo

def repository_out(services, repo) -> RepositoryOut:
    return RepositoryOut(**repo.__dict__, chunk_count=services.store.count_chunks(repo.id))

def require_ready(repo) -> None:
    if repo.last_indexed_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Repository is {repo.status}; wait for indexing to finish")

def safe_dir_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", name)[:80] or "repo"

def run_indexing(services, repo_id: int) -> None:
    repo = services.store.get_repository(repo_id)
    with services.index_lock:
        try:
            if repo.source_url:
                services.store.set_repository_status(repo_id, "cloning")
                clone_or_update(repo.source_url, Path(repo.root_path))
            services.store.set_repository_status(repo_id, "indexing")
            report = services.indexer.index(
                repo_id, repo.root_path,
                progress=lambda message: services.store.set_repository_status(repo_id, "indexing", message),
            )
            summary = (f"{report.files_seen} files, {report.total_chunks} chunks, {report.graph_edges} graph edges; "
                       f"re-embedded {report.files_changed} changed files in {report.seconds}s")
            services.store.set_repository_status(
                repo_id, "ready", summary, embedding_model=services.embedding_model_name, indexed=True,
            )
        except GitSourceError as exc:
            services.store.set_repository_status(repo_id, "failed", str(exc))
        except Exception as exc:
            logger.exception("indexing failed", extra={"repo_id": repo_id})
            services.store.set_repository_status(repo_id, "failed", f"{type(exc).__name__}: {exc}")

@router.get("/repos", response_model=list[RepositoryOut])
def list_repositories(request: Request):
    services = services_of(request)
    return [repository_out(services, r) for r in services.store.list_repositories()]

@router.post("/repos", response_model=RepositoryOut, status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(rate_limited)])
def create_repository(body: CreateRepository, background: BackgroundTasks, request: Request):
    services = services_of(request)
    if body.git_url:
        try:
            url = validate_git_url(body.git_url)
        except GitSourceError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        name = body.name or repo_name_from_url(url)
        root = services.settings.repos_dir / safe_dir_name(f"{name}-{hashlib.sha1(url.encode()).hexdigest()[:8]}")
        repo_id = services.store.upsert_repository(name, str(root.resolve()), source_url=url)
    else:
        if not services.settings.allow_local_paths:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Indexing local paths is disabled on this server")
        root = Path(body.path).expanduser().resolve()
        if not root.is_dir():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{root} is not a directory")
        repo_id = services.store.upsert_repository(body.name or root.name, str(root))

    services.store.set_repository_status(repo_id, "queued")
    background.add_task(run_indexing, services, repo_id)
    return repository_out(services, services.store.get_repository(repo_id))

@router.get("/repos/{repo_id}", response_model=RepositoryOut)
def get_repository(repo_id: int, request: Request):
    services = services_of(request)
    return repository_out(services, repository_or_404(services, repo_id))

@router.post("/repos/{repo_id}/reindex", response_model=RepositoryOut, status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(rate_limited)])
def reindex_repository(repo_id: int, background: BackgroundTasks, request: Request):
    services = services_of(request)
    repository_or_404(services, repo_id)
    services.store.set_repository_status(repo_id, "queued")
    background.add_task(run_indexing, services, repo_id)
    return repository_out(services, services.store.get_repository(repo_id))

@router.delete("/repos/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(repo_id: int, request: Request):
    services = services_of(request)
    repo = repository_or_404(services, repo_id)
    with services.index_lock:
        services.vectors.drop(repo_id)
        services.graphs.delete(repo_id)
        services.store.delete_repository(repo_id)
        # only remove checkouts we cloned ourselves, never a user's local folder
        if repo.source_url and Path(repo.root_path).resolve().is_relative_to(services.settings.repos_dir.resolve()):
            shutil.rmtree(repo.root_path, ignore_errors=True)

@router.post("/repos/{repo_id}/search", dependencies=[Depends(rate_limited)])
def search(repo_id: int, body: SearchRequest, request: Request):
    services = services_of(request)
    require_ready(repository_or_404(services, repo_id))
    results = services.retriever.retrieve(repo_id, body.query, mode=body.mode, top_k=body.top_k)
    return [
        {
            "name": r.chunk.name, "parent_class": r.chunk.parent_class, "chunk_type": r.chunk.chunk_type,
            "file_path": r.chunk.file_path, "start_line": r.chunk.start_line, "end_line": r.chunk.end_line,
            "language": r.chunk.language, "score": round(r.score, 4), "retrieved_by": sorted(r.sources),
            "reasons": r.reasons, "source": r.chunk.source,
        }
        for r in results
    ]

@router.post("/repos/{repo_id}/query", dependencies=[Depends(rate_limited)])
def query(repo_id: int, body: QueryRequest, request: Request):
    services = services_of(request)
    repo = repository_or_404(services, repo_id)
    require_ready(repo)
    if services.llm is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No LLM configured: set GROQ_API_KEY")

    conversation_id = body.conversation_id
    if conversation_id:
        conversation = services.store.get_conversation(conversation_id)
        if conversation is None or conversation[1] != repo_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    history = services.store.get_messages(conversation_id) if conversation_id else []

    try:
        result = RagPipeline(services).run(repo_id, body.question, history)
    except LLMUnavailableError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except Exception as exc:
        if type(exc).__name__ in ("RateLimitError", "APIStatusError", "APIConnectionError", "APITimeoutError"):
            logger.warning("LLM provider error", extra={"error": str(exc)})
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The LLM provider is unavailable or rate limited; try again shortly") from exc
        raise

    if not conversation_id:
        conversation_id = services.store.create_conversation(repo_id, body.question[:80])
    services.store.add_message(conversation_id, "user", body.question)
    services.store.add_message(conversation_id, "assistant", result.answer, {
        "references": result.references, "verified": result.verified, "corrections": result.corrections,
    })
    logger.info("answered question", extra={
        "repo_id": repo_id, "verified": result.verified, "corrections": result.corrections,
        "sources": len(result.sources),
    })
    return {"conversation_id": conversation_id, **result.to_dict()}

@router.get("/repos/{repo_id}/conversations")
def list_conversations(repo_id: int, request: Request):
    services = services_of(request)
    repository_or_404(services, repo_id)
    return [{"id": c[0], "title": c[1], "created_at": c[2]} for c in services.store.list_conversations(repo_id)]

@router.get("/conversations/{conversation_id}/messages")
def conversation_messages(conversation_id: str, request: Request):
    services = services_of(request)
    if services.store.get_conversation(conversation_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return services.store.get_messages(conversation_id)

@router.get("/repos/{repo_id}/graph/neighbors")
def graph_neighbors(repo_id: int, file_path: str, name: str, request: Request, parent_class: str | None = None):
    services = services_of(request)
    repository_or_404(services, repo_id)
    graph = services.graphs.load(repo_id)
    nid = node_id(file_path, name, parent_class)
    if nid not in graph:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Symbol not found in the code graph")

    def describe(other, relation):
        data = graph.nodes[other]
        return {"node_id": other, "relation": relation, "name": data.get("name"), "file_path": data.get("file_path"),
                "parent_class": data.get("parent_class"), "start_line": data.get("start_line")}

    outgoing = [describe(v, d["relation"]) for _, v, d in graph.out_edges(nid, data=True)]
    incoming = [describe(u, d["relation"]) for u, _, d in graph.in_edges(nid, data=True)]
    return {"node_id": nid, "calls": [n for n in outgoing if n["relation"] == "calls"],
            "called_by": [n for n in incoming if n["relation"] == "calls"],
            "documented_by": [n for n in incoming if n["relation"] == "documents"]}
