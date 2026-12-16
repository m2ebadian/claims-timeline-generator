from pydantic import BaseModel, Field

from timeline_pipeline.schema import Artifact, TextCoverage


# filename is for display. source_key is the path inside the case, so the
# person reading the report can find the file (None for uploads)

class LoadedFile(BaseModel):
    artifact_id: str
    filename: str
    source_key: str | None = None
    characters: int = Field(ge=0)
    pages: int = Field(ge=1)


class FailedFile(BaseModel):
    filename: str
    reason: str
    artifact_id: str | None = None
    source_key: str | None = None


class IngestionWarning(BaseModel):
    filename: str
    message: str
    artifact_id: str | None = None
    source_key: str | None = None


class CoverageGap(BaseModel):
    artifact_id: str
    filename: str
    source_key: str | None = None
    text_coverage: TextCoverage
    needs_ocr: bool
    pages_without_text: list[int]


class IngestionReport(BaseModel):
    case_id: str
    loaded: list[LoadedFile] = []
    failed: list[FailedFile] = []
    warnings: list[IngestionWarning] = []
    incomplete_coverage: list[CoverageGap] = []

    def add_artifact(self, artifact: Artifact) -> None:
        if artifact.case_id != self.case_id:
            raise ValueError(f"artifact {artifact.artifact_id} is from a different case")

        self.loaded.append(LoadedFile(
            artifact_id=artifact.artifact_id,
            filename=artifact.filename,
            source_key=artifact.source_key,
            characters=len(artifact.text),
            pages=len(artifact.pages),
        ))

        # a scan can have a bit of text (like a page number) and still need OCR
        missing_text = artifact.text_coverage != TextCoverage.COMPLETE
        if missing_text or artifact.needs_ocr:
            self.incomplete_coverage.append(CoverageGap(
                artifact_id=artifact.artifact_id,
                filename=artifact.filename,
                source_key=artifact.source_key,
                text_coverage=artifact.text_coverage,
                needs_ocr=artifact.needs_ocr,
                pages_without_text=artifact.empty_pages(),
            ))

    def add_failure(self, filename: str, reason: str, artifact_id: str | None = None,
                    source_key: str | None = None) -> None:
        self.failed.append(FailedFile(
            filename=filename, reason=reason, artifact_id=artifact_id, source_key=source_key,
        ))

    def add_warning(self, filename: str, message: str, artifact_id: str | None = None,
                    source_key: str | None = None) -> None:
        self.warnings.append(IngestionWarning(
            filename=filename, message=message, artifact_id=artifact_id, source_key=source_key,
        ))
