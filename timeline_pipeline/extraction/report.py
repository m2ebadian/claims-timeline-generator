"""What happened while extracting one case, mirroring IngestionReport."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

ExtractionStatus = Literal["extracted", "cached", "failed", "skipped"]


class ArtifactExtractionResult(BaseModel):
    artifact_id: str
    filename: str
    status: ExtractionStatus
    events: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


class ExtractionReport(BaseModel):
    case_id: str
    model: str
    prompt_version: str
    results: list[ArtifactExtractionResult] = []

    def add(self, result: ArtifactExtractionResult) -> None:
        self.results.append(result)

    def of_status(self, status: ExtractionStatus) -> list[ArtifactExtractionResult]:
        return [result for result in self.results if result.status == status]

    @property
    def events(self) -> int:
        return sum(result.events for result in self.results)

    @property
    def input_tokens(self) -> int:
        return sum(result.input_tokens for result in self.results)

    @property
    def output_tokens(self) -> int:
        return sum(result.output_tokens for result in self.results)

    def summary(self) -> str:
        counts = ", ".join(
            f"{len(self.of_status(status))} {status}"
            for status in ("extracted", "cached", "failed", "skipped")
        )
        lines = [
            f"case {self.case_id}: {counts} "
            f"({self.events} events, {self.input_tokens}/{self.output_tokens} tokens, "
            f"model {self.model}, prompt {self.prompt_version})"
        ]
        for result in self.results:
            if result.status in ("failed", "skipped"):
                label = "FAILED" if result.status == "failed" else "skipped"
                lines.append(f"  {label}  {result.filename}: {result.error}")
            else:
                lines.append(
                    f"  {result.status:<9} {result.filename}: {result.events} events, "
                    f"{result.input_tokens}/{result.output_tokens} tokens"
                )
        return "\n".join(lines)
