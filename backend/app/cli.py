import argparse
import json
import logging
from pathlib import Path
from app.services import build_services
from app.settings import get_settings

def index_command(services, args):
    root = Path(args.path).resolve()
    repo_id = services.store.upsert_repository(args.name or root.name, str(root))
    services.store.set_repository_status(repo_id, "indexing")
    report = services.indexer.index(repo_id, root, progress=lambda m: print(f"  {m}"))
    services.store.set_repository_status(repo_id, "ready", embedding_model=services.embedding_model_name, indexed=True)
    print(json.dumps(report.to_dict(), indent=2))

def reindex_command(services, args):
    repo = services.store.get_repository(args.repo_id)
    if repo is None:
        raise SystemExit(f"No repository with id {args.repo_id}")
    report = services.indexer.index(repo.id, repo.root_path, progress=lambda m: print(f"  {m}"))
    services.store.set_repository_status(repo.id, "ready", embedding_model=services.embedding_model_name, indexed=True)
    print(json.dumps(report.to_dict(), indent=2))

def repos_command(services, args):
    for repo in services.store.list_repositories():
        print(f"{repo.id:>3}  {repo.name:<24} {repo.status:<10} {repo.last_indexed_at or '-':<20} {repo.root_path}")

def search_command(services, args):
    for r in services.retriever.retrieve(args.repo_id, args.query, mode=args.mode):
        reasons = f"  ({'; '.join(r.reasons)})" if r.reasons else ""
        print(f"{r.score:.3f}  [{','.join(sorted(r.sources))}]  {r.chunk.name:<28} {r.citation}{reasons}")

def ask_command(services, args):
    from app.rag.pipeline import RagPipeline

    if services.llm is None:
        raise SystemExit("Set GROQ_API_KEY in backend/.env to ask questions")
    result = RagPipeline(services).run(args.repo_id, args.question)
    print(result.answer)
    print("\nReferences:")
    for ref in result.references:
        print(f"  {'ok ' if ref['verified'] else 'BAD'} {ref['name']}  {ref['file_path']}")
    print(f"\nverified={result.verified} corrections={result.corrections}")

def main():
    parser = argparse.ArgumentParser(prog="codebase-rag")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("index", help="index a local repository")
    p.add_argument("path")
    p.add_argument("--name")
    p.set_defaults(func=index_command)

    p = sub.add_parser("reindex", help="re-index only the files that changed")
    p.add_argument("repo_id", type=int)
    p.set_defaults(func=reindex_command)

    p = sub.add_parser("repos", help="list indexed repositories")
    p.set_defaults(func=repos_command)

    p = sub.add_parser("search", help="run retrieval only")
    p.add_argument("repo_id", type=int)
    p.add_argument("query")
    p.add_argument("--mode", choices=("hybrid", "semantic"), default="hybrid")
    p.set_defaults(func=search_command)

    p = sub.add_parser("ask", help="ask a question with verification")
    p.add_argument("repo_id", type=int)
    p.add_argument("question")
    p.set_defaults(func=ask_command)

    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    services = build_services(get_settings())
    try:
        args.func(services, args)
    finally:
        services.close()

if __name__ == "__main__":
    main()
