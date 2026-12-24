"""Retrieval and hallucination evaluation against the labelled question set.

    python eval/run_eval.py                       # retrieval only, no LLM needed
    python eval/run_eval.py --llm --limit 20      # also measure hallucinations
    python eval/run_eval.py --min-recall 0.6      # exit non-zero below a threshold (CI)
"""

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.rag.pipeline import RagPipeline
from app.services import build_services
from app.settings import Settings

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent.parent
KS = (5, 10)

def retrieval_metrics(ranked: list[str], relevant: set[str], k: int) -> dict:
    top = []
    for node in ranked:
        if node not in top:
            top.append(node)
    top = top[:k]
    hits = [n for n in top if n in relevant]
    first = next((i for i, n in enumerate(top, start=1) if n in relevant), None)
    return {
        "recall": len(set(hits)) / len(relevant),
        "precision": len(hits) / k,
        "hit": 1.0 if hits else 0.0,
        "mrr": 1.0 / first if first else 0.0,
    }

def summarize(per_question: list[dict]) -> dict:
    return {metric: round(mean(q[metric] for q in per_question), 3) for metric in per_question[0]}

# semantic is the baseline; the middle row isolates what test demotion alone buys
RETRIEVAL_CONFIGS = {
    "semantic": {"mode": "semantic"},
    "hybrid (no test demotion)": {"mode": "hybrid", "demote_tests": False},
    "hybrid": {"mode": "hybrid"},
}

def evaluate_retrieval(services, repo_id: int, questions: list[dict]) -> dict:
    results = {}
    retriever = services.retriever
    for label, config in RETRIEVAL_CONFIGS.items():
        retriever.demote_tests = config.get("demote_tests", True)
        per_k = {k: [] for k in KS}
        misses = []
        for q in questions:
            hits = retriever.retrieve(repo_id, q["question"], mode=config["mode"], top_k=max(KS), max_chunks=max(KS))
            ranked = [r.node_id for r in hits]
            for k in KS:
                per_k[k].append(retrieval_metrics(ranked, set(q["relevant"]), k))
            if not set(ranked[:max(KS)]) & set(q["relevant"]):
                misses.append(q["id"])
        results[label] = {f"@{k}": summarize(per_k[k]) for k in KS}
        results[label]["missed_questions"] = misses
    retriever.demote_tests = True
    return results

def evaluate_answers(services, repo_id: int, questions: list[dict], pause: float) -> dict:
    pipeline = RagPipeline(services)
    rows, failures = [], []
    for q in questions:
        started = time.perf_counter()
        try:
            result = pipeline.run(repo_id, q["question"])
        except Exception as exc:
            print(f"  q{q['id']}: failed ({type(exc).__name__}: {exc})")
            failures.append(q["id"])
            continue
        verify_steps = [t for t in result.trace if t["step"] == "verify"]
        draft_issues = verify_steps[0].get("issues", []) if verify_steps else []
        cited = {f"{r['file_path']}::{r['name']}" for r in result.references if r["verified"]}
        rows.append({
            "id": q["id"],
            "draft_hallucinated": bool(draft_issues),
            "draft_issue_count": len(draft_issues),
            "final_hallucinated": not result.verified,
            "final_issue_count": len(result.issues),
            "corrections": result.corrections,
            "references": len(result.references),
            "cites_ground_truth": bool(cited & set(q["relevant"])),
            "draft_issues": draft_issues,
            "remaining_issues": [i["message"] for i in result.issues],
            "seconds": round(time.perf_counter() - started, 1),
        })
        print(f"  q{q['id']}: draft_issues={len(draft_issues)} final_verified={result.verified} corrections={result.corrections}")
        time.sleep(pause)

    if not rows:
        return {"answered": 0}
    return {
        "answered": len(rows),
        "failed_questions": failures,
        "hallucination_rate_without_verification": round(mean(r["draft_hallucinated"] for r in rows), 3),
        "hallucination_rate_with_verification": round(mean(r["final_hallucinated"] for r in rows), 3),
        "answers_corrected": sum(1 for r in rows if r["corrections"]),
        "mean_corrections": round(mean(r["corrections"] for r in rows), 2),
        "cites_ground_truth_rate": round(mean(r["cites_ground_truth"] for r in rows), 3),
        "mean_seconds": round(mean(r["seconds"] for r in rows), 1),
        "per_question": rows,
    }

def markdown_report(report: dict) -> str:
    lines = [
        "# Evaluation results", "",
        f"Repository: {report['repository']} · {report['questions']} labelled questions · "
        f"embeddings: `{report['embedding_model']}`", "",
        "## Retrieval", "",
        "| Mode | Recall@5 | Precision@5 | MRR@5 | Recall@10 | Hit@10 | MRR@10 |",
        "|---|---|---|---|---|---|---|",
    ]
    for mode in RETRIEVAL_CONFIGS:
        r = report["retrieval"][mode]
        lines.append(f"| {mode} | {r['@5']['recall']:.3f} | {r['@5']['precision']:.3f} | {r['@5']['mrr']:.3f} | "
                     f"{r['@10']['recall']:.3f} | {r['@10']['hit']:.3f} | {r['@10']['mrr']:.3f} |")
    answers = report.get("answers")
    if answers and answers.get("answered"):
        lines += [
            "", "## Hallucinated references", "",
            f"Generation model `{report['generation_model']}`, {answers['answered']} questions"
            + (f" ({len(answers['failed_questions'])} more not answered: provider rate limit)." if answers.get("failed_questions") else "."),
            "",
            "| | Answers citing non-existent code |", "|---|---|",
            f"| Without verification (first draft) | {answers['hallucination_rate_without_verification']:.1%} |",
            f"| With verify-and-correct loop | {answers['hallucination_rate_with_verification']:.1%} |",
            "",
            f"{answers['answers_corrected']} answers needed a correction (mean {answers['mean_corrections']} rounds). "
            f"{answers['cites_ground_truth_rate']:.0%} of answers cite at least one ground-truth function.",
        ]
    return "\n".join(lines) + "\n"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=str(REPO_ROOT), help="repository to index (defaults to this one)")
    parser.add_argument("--questions", default=str(EVAL_DIR / "questions.json"))
    parser.add_argument("--embedding-backend", default=None)
    parser.add_argument("--llm", action="store_true", help="also run the full pipeline and measure hallucinations")
    parser.add_argument("--limit", type=int, default=None, help="number of questions for the LLM run")
    parser.add_argument("--pause", type=float, default=2.0, help="seconds between LLM questions (free-tier rate limits)")
    parser.add_argument("--min-recall", type=float, default=None, help="fail if hybrid recall@10 is below this")
    parser.add_argument("--max-hallucination-rate", type=float, default=None, help="fail if the verified rate is above this")
    parser.add_argument("--output", default=str(EVAL_DIR / "results"))
    parser.add_argument("--data-dir", default=None, help="reuse an index between runs (re-indexing is incremental)")
    args = parser.parse_args()

    questions = json.loads(Path(args.questions).read_text(encoding="utf8"))["questions"]
    with tempfile.TemporaryDirectory() as temp_dir:
        overrides = {"data_dir": Path(args.data_dir or temp_dir)}
        if args.embedding_backend:
            overrides["embedding_backend"] = args.embedding_backend
        settings = Settings(**overrides)
        services = build_services(settings)
        try:
            repo_id = services.store.upsert_repository("eval", str(Path(args.repo).resolve()))
            print("Indexing", args.repo)
            index = services.indexer.index(repo_id, args.repo)
            services.store.set_repository_status(repo_id, "ready", embedding_model=services.embedding_model_name, indexed=True)
            print(f"  {index.total_chunks} chunks, {index.graph_edges} graph edges in {index.seconds}s")

            graph = services.graphs.load(repo_id)
            unknown = sorted({n for q in questions for n in q["relevant"] if n not in graph})
            if unknown:
                print("Ground-truth nodes missing from the graph (fix questions.json):", *unknown, sep="\n  ")
                sys.exit(2)

            report = {
                "repository": "Codebase-RAG (this repository)" if Path(args.repo).resolve() == REPO_ROOT else args.repo,
                "questions": len(questions), "embedding_model": services.embedding_model_name,
                "retrieval": evaluate_retrieval(services, repo_id, questions),
            }
            if args.llm:
                if services.llm is None:
                    sys.exit("--llm needs GROQ_API_KEY")
                report["generation_model"] = services.llm.generation_model
                print("Answering questions with", services.llm.generation_model)
                report["answers"] = evaluate_answers(services, repo_id, questions[:args.limit], args.pause)
        finally:
            services.close()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "results.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    (output / "results.md").write_text(markdown_report(report), encoding="utf8")
    print(markdown_report(report))

    failed = False
    hybrid_recall = report["retrieval"]["hybrid"]["@10"]["recall"]
    if args.min_recall is not None and hybrid_recall < args.min_recall:
        print(f"FAIL: hybrid recall@10 {hybrid_recall:.3f} < {args.min_recall}")
        failed = True
    answers = report.get("answers") or {}
    rate = answers.get("hallucination_rate_with_verification")
    if args.max_hallucination_rate is not None and rate is not None and rate > args.max_hallucination_rate:
        print(f"FAIL: hallucination rate {rate:.3f} > {args.max_hallucination_rate}")
        failed = True
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
