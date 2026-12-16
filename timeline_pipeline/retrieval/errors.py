# Kept free of LlamaIndex/Pinecone imports so the pipeline can catch these without loading them.


class RetrievalError(Exception):
    pass


class CaseIsolationError(Exception):
    pass


class IncompleteCaseError(RetrievalError):
    """Pinecone doesn't (yet) hold every record the manifest promises."""
