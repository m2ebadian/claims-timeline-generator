# Artifact text -> LlamaIndex nodes. No network here, so it can be tested offline.
# Every node's text is exactly artifact.text[char_start:char_end].

import json
import re
import uuid

from llama_index.core import Document
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.schema import TextNode

from timeline_pipeline import config
from timeline_pipeline.schema import ID_NAMESPACE, Artifact, Case

# only the passage and the file name get embedded, the ids and offsets don't
EMBEDDED_KEYS = {"filename"}


class ChunkOffsetError(Exception):
    pass


def stable_chunk_id(artifact_id: str, char_start: int, char_end: int) -> str:
    # the same artifact and span always gives the same id, so re-indexing overwrites
    name = json.dumps([artifact_id, char_start, char_end])
    return "chunk-" + uuid.uuid5(ID_NAMESPACE, name).hex


def split_sentences(text: str) -> list[str]:
    # cut after . ! ? when whitespace follows, keeping every character. Used instead of
    # NLTK punkt, which needs downloaded data and refuses uv's hardlinked copy of it.
    return [part for part in re.split(r"(?<=[.!?])(?=\s)", text) if part]


def make_splitter() -> SentenceSplitter:
    return SentenceSplitter(
        chunk_size=config.CHUNK_SIZE_TOKENS,
        chunk_overlap=config.CHUNK_OVERLAP_TOKENS,
        chunking_tokenizer_fn=split_sentences,
        include_prev_next_rel=False,  # those links would point at the random ids we replace
    )


def is_readable(artifact: Artifact) -> bool:
    return bool(artifact.text.strip())


def artifact_nodes(artifact: Artifact, splitter: SentenceSplitter | None = None) -> list[TextNode]:
    if not is_readable(artifact):
        return []

    splitter = splitter or make_splitter()
    doc = Document(
        id_=artifact.artifact_id,
        text=artifact.text,
        metadata={
            "case_id": artifact.case_id,
            "artifact_id": artifact.artifact_id,
            "filename": artifact.filename,
            "source_key": artifact.source_key or artifact.filename,
        },
    )

    nodes = []
    covered = 0
    for number, node in enumerate(splitter.get_nodes_from_documents([doc])):
        start = node.start_char_idx
        end = node.end_char_idx
        # LlamaIndex finds offsets with str.find, so check them instead of trusting them
        if start is None or end is None or artifact.text[start:end] != node.text:
            raise ChunkOffsetError(
                f"chunk {number} of {artifact.filename} doesn't match the artifact text at its offsets"
            )
        if nodes and start <= nodes[-1].start_char_idx:
            raise ChunkOffsetError(f"chunk {number} of {artifact.filename} doesn't move forward")
        if artifact.text[covered:start].strip():
            raise ChunkOffsetError(f"text before chunk {number} of {artifact.filename} isn't in any chunk")
        covered = max(covered, end)

        node.id_ = stable_chunk_id(artifact.artifact_id, start, end)
        node.metadata["chunk_index"] = number
        node.metadata["char_start"] = start
        node.metadata["char_end"] = end
        if artifact.mime_type == "application/pdf":
            # only PDF pages are real pages; TXT/DOCX have one logical page
            node.metadata["page_start"] = artifact.page_for_offset(start)
            node.metadata["page_end"] = artifact.page_for_offset(end - 1)

        hidden = [key for key in node.metadata if key not in EMBEDDED_KEYS]
        node.excluded_embed_metadata_keys = hidden
        node.excluded_llm_metadata_keys = hidden
        nodes.append(node)

    if artifact.text[covered:].strip():
        raise ChunkOffsetError(f"the end of {artifact.filename} isn't in any chunk")
    return nodes


def case_nodes(case: Case) -> tuple[list[TextNode], list[Artifact]]:
    # returns the nodes and the artifacts that had no text to index (images waiting for OCR)
    splitter = make_splitter()
    nodes = []
    skipped = []
    for artifact in case.artifacts:
        if is_readable(artifact):
            nodes.extend(artifact_nodes(artifact, splitter))
        else:
            skipped.append(artifact)
    return nodes, skipped
