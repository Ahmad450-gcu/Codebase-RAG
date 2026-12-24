# Evaluation results

Repository: Codebase-RAG (this repository) · 44 labelled questions · embeddings: `BAAI/bge-small-en-v1.5`

## Retrieval

| Mode | Recall@5 | Precision@5 | MRR@5 | Recall@10 | Hit@10 | MRR@10 |
|---|---|---|---|---|---|---|
| semantic | 0.598 | 0.159 | 0.481 | 0.674 | 0.750 | 0.492 |
| hybrid (no test demotion) | 0.633 | 0.168 | 0.534 | 0.697 | 0.773 | 0.543 |
| hybrid | 0.720 | 0.195 | 0.647 | 0.739 | 0.795 | 0.647 |

## Hallucinated references

Generation model `openai/gpt-oss-120b`, 14 questions (6 more not answered: provider rate limit).

| | Answers citing non-existent code |
|---|---|
| Without verification (first draft) | 21.4% |
| With verify-and-correct loop | 0.0% |

3 answers needed a correction (mean 0.29 rounds). 86% of answers cite at least one ground-truth function.
