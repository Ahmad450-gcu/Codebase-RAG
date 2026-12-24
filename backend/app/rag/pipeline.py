import logging
import time
from dataclasses import dataclass, field
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from app.rag.prompts import (
    MAX_CONTEXT_CHARS, answer_messages, correction_feedback, format_context, query_messages,
)
from app.rag.schemas import GroundedAnswer, SearchQueries
from app.rag.verifier import AnswerVerifier, VerificationResult
from app.retrieval.hybrid import RetrievedChunk

logger = logging.getLogger(__name__)

class RagState(TypedDict, total=False):
    repo_id: int
    repo_name: str
    question: str
    history: list[dict]
    queries: list[str]
    retrieved: list[RetrievedChunk]
    context: str
    answer: GroundedAnswer
    verification: VerificationResult
    feedback: str | None
    corrections: int
    trace: list[dict]

@dataclass
class RagResult:
    answer: str
    references: list[dict]
    verified: bool
    corrections: int
    sources: list[dict]
    trace: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "answer": self.answer, "references": self.references, "verified": self.verified,
            "corrections": self.corrections, "sources": self.sources, "trace": self.trace, "issues": self.issues,
        }

def traced(step: str):
    def decorator(fn):
        def wrapper(self, state: RagState) -> dict:
            self.emit({"type": "start", "step": step})
            started = time.perf_counter()
            update = fn(self, state)
            event = {"step": step, "ms": round((time.perf_counter() - started) * 1000), **update.pop("_event", {})}
            update["trace"] = [*state.get("trace", []), event]
            self.emit({"type": "done", **event})
            return update
        return wrapper
    return decorator

class RagPipeline:
    def __init__(self, services, max_corrections: int | None = None, retrieval_mode: str = "hybrid",
                 verify: bool = True, rewrite_queries: bool = True, on_event=None):
        self.services = services
        self.on_event = on_event
        self.llm = services.llm
        self.retriever = services.retriever
        self.verifier = AnswerVerifier(services.store)
        self.max_corrections = services.settings.max_corrections if max_corrections is None else max_corrections
        self.retrieval_mode = retrieval_mode
        self.verify_answers = verify
        self.rewrite_queries = rewrite_queries
        self.graph = self._build_graph()

    def emit(self, event: dict) -> None:
        if self.on_event is not None:
            self.on_event(event)

    def _build_graph(self):
        graph = StateGraph(RagState)
        graph.add_node("plan_queries", self.plan_queries)
        graph.add_node("retrieve", self.retrieve)
        graph.add_node("generate", self.generate)
        graph.add_node("verify", self.verify)
        graph.add_node("correct", self.correct)
        graph.add_edge(START, "plan_queries")
        graph.add_edge("plan_queries", "retrieve")
        graph.add_edge("retrieve", "generate")
        graph.add_edge("generate", "verify")
        graph.add_conditional_edges("verify", self.route_after_verify, {"correct": "correct", "done": END})
        graph.add_edge("correct", "retrieve")
        return graph.compile()

    @traced("plan_queries")
    def plan_queries(self, state: RagState) -> dict:
        queries = [state["question"]]
        if self.rewrite_queries:
            try:
                plan = self.llm.structured(query_messages(state["question"], state.get("history", [])), SearchQueries, role="grader")
                queries = list(dict.fromkeys([q.strip() for q in plan.queries if q.strip()][:3])) or queries
            except Exception:
                logger.warning("query rewriting failed, using the original question", exc_info=True)
        return {"queries": queries, "_event": {"queries": queries}}

    @traced("retrieve")
    def retrieve(self, state: RagState) -> dict:
        queries = state["queries"]
        primary = queries[0] if self.rewrite_queries else state["question"]
        extra = [q for q in queries if q != primary]
        # the user's own words always take part, rewrites only add recall
        if state["question"] not in (primary, *extra):
            extra.append(state["question"])
        retrieved = self.retriever.retrieve(state["repo_id"], primary, extra_queries=extra, mode=self.retrieval_mode)
        return {
            "retrieved": retrieved,
            "context": format_context(retrieved, MAX_CONTEXT_CHARS),
            "_event": {"chunks": [{"name": r.chunk.name, "citation": r.citation, "sources": sorted(r.sources)} for r in retrieved]},
        }

    @traced("generate")
    def generate(self, state: RagState) -> dict:
        messages = answer_messages(
            state["repo_name"], state["question"], state["context"], state.get("history", []), state.get("feedback"),
        )
        answer = self.llm.structured(messages, GroundedAnswer, role="generation")
        return {"answer": answer, "_event": {"references": [r.name for r in answer.references]}}

    @traced("verify")
    def verify(self, state: RagState) -> dict:
        if not self.verify_answers:
            return {"verification": VerificationResult(), "_event": {"skipped": True}}
        result = self.verifier.verify(state["repo_id"], state["answer"], state["context"])
        return {
            "verification": result,
            "_event": {"verified": result.verified, "issues": [i.message for i in result.issues]},
        }

    def route_after_verify(self, state: RagState) -> str:
        if state["verification"].verified or state.get("corrections", 0) >= self.max_corrections:
            return "done"
        return "correct"

    @traced("correct")
    def correct(self, state: RagState) -> dict:
        issues = state["verification"].issues
        # search again for what the model got wrong, so a real counterpart can surface
        extra = [i.subject for i in issues if i.kind in ("symbol_not_found", "wrong_file", "unknown_identifier")]
        return {
            "feedback": correction_feedback(issues),
            "queries": list(dict.fromkeys([*state["queries"], *extra])),
            "corrections": state.get("corrections", 0) + 1,
            "_event": {"attempt": state.get("corrections", 0) + 1, "requery": extra},
        }

    def run(self, repo_id: int, question: str, history: list[dict] | None = None) -> RagResult:
        repo = self.services.store.get_repository(repo_id)
        state = self.graph.invoke({
            "repo_id": repo_id, "repo_name": repo.name if repo else str(repo_id), "question": question,
            "history": history or [], "corrections": 0, "trace": [], "feedback": None,
        })
        return self._result(state)

    def _result(self, state: RagState) -> RagResult:
        verification: VerificationResult = state["verification"]
        checks = verification.references or [None] * len(state["answer"].references)
        references = []
        for ref, check in zip(state["answer"].references, checks, strict=True):
            references.append({
                "name": ref.name, "file_path": check.resolved_file if check and check.resolved_file else ref.file_path,
                "start_line": check.resolved_lines[0] if check and check.resolved_lines else ref.start_line,
                "end_line": check.resolved_lines[1] if check and check.resolved_lines else ref.end_line,
                "verified": bool(check.verified) if check else not self.verify_answers,
            })
        sources = [
            {
                "name": r.chunk.name, "parent_class": r.chunk.parent_class, "chunk_type": r.chunk.chunk_type,
                "file_path": r.chunk.file_path, "start_line": r.chunk.start_line, "end_line": r.chunk.end_line,
                "language": r.chunk.language, "score": round(r.score, 4), "retrieved_by": sorted(r.sources),
                "reasons": r.reasons, "source": r.chunk.source,
            }
            for r in state["retrieved"]
        ]
        return RagResult(
            answer=state["answer"].answer, references=references,
            verified=verification.verified, corrections=state.get("corrections", 0), sources=sources,
            trace=state.get("trace", []),
            issues=[{"kind": i.kind, "subject": i.subject, "message": i.message} for i in verification.issues],
        )
