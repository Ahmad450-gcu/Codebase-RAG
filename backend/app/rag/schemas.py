from pydantic import BaseModel, Field

class CodeReference(BaseModel):
    name: str = Field(description="Function, method, class or type name exactly as defined, e.g. build_graph or Parser.parse. Use the file name for whole-file references.")
    file_path: str = Field(description="Repository-relative path exactly as shown in the context header.")
    start_line: int | None = Field(default=None, description="First line of the referenced code, from the context header.")
    end_line: int | None = Field(default=None, description="Last line of the referenced code, from the context header.")

class GroundedAnswer(BaseModel):
    answer: str = Field(description="Markdown answer to the question, grounded only in the provided context.")
    references: list[CodeReference] = Field(default_factory=list, description="Every function, class or file the answer mentions.")

class SearchQueries(BaseModel):
    queries: list[str] = Field(description="One to three standalone search queries for a code search engine.")
