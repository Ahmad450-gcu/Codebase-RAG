from pydantic import BaseModel, Field, model_validator

class CreateRepository(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    path: str | None = Field(default=None, description="Local directory to index (when the server allows it)")
    git_url: str | None = Field(default=None, description="Public https git URL to clone and index")

    @model_validator(mode="after")
    def exactly_one_source(self):
        if bool(self.path) == bool(self.git_url):
            raise ValueError("Provide exactly one of path or git_url")
        return self

class RepositoryOut(BaseModel):
    id: int
    name: str
    root_path: str
    source_url: str | None
    status: str
    status_detail: str | None
    embedding_model: str | None
    last_indexed_at: str | None
    chunk_count: int = 0

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    mode: str = Field(default="hybrid", pattern="^(hybrid|semantic)$")
    top_k: int | None = Field(default=None, ge=1, le=50)

class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None
