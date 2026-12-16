# Index and search one case at a time. Every case gets its own Pinecone namespace,
# and searches also filter on case_id and check every hit, so one case can't see another.

import os
from dataclasses import dataclass

from llama_index.core import StorageContext, VectorStoreIndex
from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.core.schema import TextNode
from llama_index.core.vector_stores.types import BasePydanticVectorStore, MetadataFilter, MetadataFilters

from timeline_pipeline import config
from timeline_pipeline.retrieval.chunks import case_nodes
from timeline_pipeline.retrieval.errors import CaseIsolationError, RetrievalError  # noqa: F401 (re-exported)
from timeline_pipeline.schema import Artifact, Case


@dataclass
class SearchHit:
    score: float
    case_id: str
    artifact_id: str
    filename: str
    source_key: str
    chunk_id: str
    char_start: int
    char_end: int
    text: str
    page_start: int | None = None
    page_end: int | None = None


@dataclass
class IndexResult:
    case_id: str
    namespace: str
    chunks: int
    indexed_artifacts: list[Artifact]
    skipped_artifacts: list[Artifact]
    removed_stale: int = 0


def case_namespace(case_id: str) -> str:
    if not case_id.startswith("case-"):
        raise ValueError(f"not a case id: {case_id!r}")
    return case_id


def vector_id(node: TextNode) -> str:
    # what PineconeVectorStore uses as the record id
    return f"{node.ref_doc_id}#{node.node_id}"


# live clients, these need the API keys
def require_env(name: str) -> str:
    value = os.getenv(name, "")
    if not value:
        raise RetrievalError(f"{name} is not set; run with: uv run --env-file .env ...")
    return value


def make_embed_model() -> BaseEmbedding:
    from llama_index.embeddings.openai_like import OpenAILikeEmbedding

    return OpenAILikeEmbedding(
        model_name=config.EMBEDDING_MODEL,
        api_base=config.OPENROUTER_BASE_URL,
        api_key=require_env("OPENROUTER_API_KEY"),
        embed_batch_size=50,
        max_retries=2,
        default_headers={"X-Title": "claims-timeline-generator"},
    )


def open_pinecone_index(index_name: str | None = None):
    from pinecone import Pinecone

    name = index_name or os.getenv("PINECONE_INDEX_NAME") or config.PINECONE_INDEX_NAME
    client = Pinecone(api_key=require_env("PINECONE_API_KEY"))
    description = client.describe_index(name)
    if description.dimension != config.EMBEDDING_DIMENSIONS:
        raise RetrievalError(
            f"Pinecone index {name} has {description.dimension} dimensions, "
            f"{config.EMBEDDING_MODEL} needs {config.EMBEDDING_DIMENSIONS}"
        )
    return client.Index(host=description.host)


def pinecone_store(pinecone_index, case_id: str) -> BasePydanticVectorStore:
    from llama_index.vector_stores.pinecone import PineconeVectorStore

    return PineconeVectorStore(
        pinecone_index=pinecone_index,
        namespace=case_namespace(case_id),
        insert_kwargs={"show_progress": False},
    )


def list_ids(pinecone_index, namespace: str) -> list[str]:
    # every record id in one namespace (Pinecone pages the listing)
    ids = []
    for page in pinecone_index.list(namespace=namespace):
        for entry in page:
            ids.append(entry if isinstance(entry, str) else entry.id)
    return ids


def remove_stale_vectors(pinecone_index, namespace: str, keep: set[str]) -> int:
    # chunks from an older run of this case (files removed, chunk settings changed)
    stale = [record_id for record_id in list_ids(pinecone_index, namespace) if record_id not in keep]

    for start in range(0, len(stale), 1000):
        pinecone_index.delete(ids=stale[start:start + 1000], namespace=namespace)
    return len(stale)


# index and search work with any LlamaIndex vector store and embedding model
def index_case(case: Case, vector_store: BasePydanticVectorStore, embed_model: BaseEmbedding,
               pinecone_index=None) -> IndexResult:
    nodes, skipped = case_nodes(case)
    indexed_ids = {node.metadata["artifact_id"] for node in nodes}
    result = IndexResult(
        case_id=case.case_id,
        namespace=case_namespace(case.case_id),
        chunks=len(nodes),
        indexed_artifacts=[a for a in case.artifacts if a.artifact_id in indexed_ids],
        skipped_artifacts=skipped,
    )

    if nodes:
        storage = StorageContext.from_defaults(vector_store=vector_store)
        VectorStoreIndex(nodes, storage_context=storage, embed_model=embed_model)

    if pinecone_index is not None:
        keep = {vector_id(node) for node in nodes}
        result.removed_stale = remove_stale_vectors(pinecone_index, result.namespace, keep)

    return result


def search_case(case_id: str, query: str, vector_store: BasePydanticVectorStore,
                embed_model: BaseEmbedding, top_k: int = 5) -> list[SearchHit]:
    index = VectorStoreIndex.from_vector_store(vector_store, embed_model=embed_model)
    only_this_case = MetadataFilters(filters=[MetadataFilter(key="case_id", value=case_id)])
    retriever = index.as_retriever(similarity_top_k=top_k, filters=only_this_case)

    hits = []
    for result in retriever.retrieve(query):
        metadata = result.node.metadata
        if metadata.get("case_id") != case_id:
            raise CaseIsolationError(
                f"search in {case_id} returned a chunk from {metadata.get('case_id')!r}"
            )
        hits.append(SearchHit(
            score=float(result.score or 0.0),
            case_id=case_id,
            artifact_id=metadata["artifact_id"],
            filename=metadata["filename"],
            source_key=metadata["source_key"],
            chunk_id=result.node.node_id,
            char_start=int(metadata["char_start"]),
            char_end=int(metadata["char_end"]),
            text=result.node.get_content(),
            page_start=metadata.get("page_start"),
            page_end=metadata.get("page_end"),
        ))
    return hits


def verify_hit(hit: SearchHit, case: Case) -> bool:
    # is the hit from this case, is its artifact still in the case, and do the stored offsets
    # (inside the text: slicing would quietly clamp bad ones) still give back exactly its text?
    if hit.case_id != case.case_id:
        return False
    for artifact in case.artifacts:
        if artifact.artifact_id == hit.artifact_id:
            if not 0 <= hit.char_start < hit.char_end <= len(artifact.text):
                return False
            return artifact.text[hit.char_start:hit.char_end] == hit.text
    return False
