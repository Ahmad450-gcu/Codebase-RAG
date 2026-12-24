from app.rag.pipeline import RagPipeline
from app.rag.schemas import CodeReference, GroundedAnswer, SearchQueries
from app.settings import Settings


class ScriptedLLM:
    generation_model = "fake-large"
    grader_model = "fake-small"

    def __init__(self, answers, queries=None):
        self.answers = list(answers)
        self.queries = queries
        self.calls = []

    def structured(self, messages, schema, role="generation"):
        self.calls.append((role, messages))
        if schema is SearchQueries:
            return SearchQueries(queries=self.queries or [messages[-1]["content"].split("Question: ")[-1]])
        return self.answers.pop(0)


class FakeServices:
    def __init__(self, components, llm, max_corrections=2):
        self.store, self.vectors, self.embedder, self.graphs, self.indexer = components
        from app.retrieval.hybrid import HybridRetriever

        self.retriever = HybridRetriever(self.store, self.vectors, self.embedder, self.graphs)
        self.llm = llm
        self.settings = Settings(max_corrections=max_corrections, _env_file=None)


GOOD = GroundedAnswer(answer="`login` issues a token with `create_token`.", references=[
    CodeReference(name="login", file_path="app/auth.py"),
    CodeReference(name="create_token", file_path="app/tokens.py"),
])
HALLUCINATED = GroundedAnswer(answer="`login` uses `issue_jwt`.", references=[
    CodeReference(name="login", file_path="app/auth.py"),
    CodeReference(name="issue_jwt", file_path="app/jwt.py"),
])


def test_verified_answer_returns_without_correction(components, indexed_repo):
    llm = ScriptedLLM([GOOD])
    result = RagPipeline(FakeServices(components, llm)).run(indexed_repo, "How does login work?")
    assert result.verified
    assert result.corrections == 0
    assert [t["step"] for t in result.trace] == ["plan_queries", "retrieve", "generate", "verify"]
    assert all(r["verified"] for r in result.references)
    assert result.sources


def test_hallucination_triggers_correction_with_feedback(components, indexed_repo):
    llm = ScriptedLLM([HALLUCINATED, GOOD])
    result = RagPipeline(FakeServices(components, llm)).run(indexed_repo, "How does login work?")
    assert result.verified
    assert result.corrections == 1
    steps = [t["step"] for t in result.trace]
    assert steps == ["plan_queries", "retrieve", "generate", "verify", "correct", "retrieve", "generate", "verify"]
    second_prompt = [m for role, m in llm.calls if role == "generation"][1][-1]["content"]
    assert "issue_jwt" in second_prompt and "app/jwt.py" in second_prompt


def test_correction_loop_is_capped(components, indexed_repo):
    llm = ScriptedLLM([HALLUCINATED] * 3)
    result = RagPipeline(FakeServices(components, llm, max_corrections=2)).run(indexed_repo, "How does login work?")
    assert result.verified is False
    assert result.corrections == 2
    assert {i["subject"] for i in result.issues} >= {"issue_jwt"}
    assert [r["verified"] for r in result.references] == [True, False]


def test_verification_can_be_disabled_for_ablation(components, indexed_repo):
    llm = ScriptedLLM([HALLUCINATED])
    result = RagPipeline(FakeServices(components, llm), verify=False).run(indexed_repo, "How does login work?")
    assert result.corrections == 0


def test_history_is_sent_to_the_model(components, indexed_repo):
    llm = ScriptedLLM([GOOD])
    history = [{"role": "user", "content": "What is UserStore?"}, {"role": "assistant", "content": "A dict-backed store."}]
    RagPipeline(FakeServices(components, llm)).run(indexed_repo, "And how do users log in?", history=history)
    generation_messages = [m for role, m in llm.calls if role == "generation"][0]
    assert any(m["content"] == "What is UserStore?" for m in generation_messages)
