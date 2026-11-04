"""Pydantic data models shared by all modules."""

from typing import Literal

from pydantic import BaseModel, Field


class Artifact(BaseModel):
    id: str  # path relative to the project root, POSIX separators
    technology: str  # CfgNet concept name, e.g. "docker-compose"
    # Dockerfile ARG defaults and ENV values (raw, declaration order); empty otherwise.
    variables: dict[str, str] = {}


class Option(BaseModel):
    id: str
    artifact: str
    key_path: str
    raw_value: str
    resolved_value: str | None = None  # None when unresolvable
    resolution: Literal["literal", "resolved", "unresolvable"] = "literal"
    value_type: str  # CfgNet ConfigType name, e.g. "PORT"
    line: int | None  # 1-based start line; None when unknown
    line_source: Literal["cfgnet", "dockerfile", "relocated", "unknown"]


class Reference(BaseModel):
    kind: Literal[
        "build",
        "env_file",
        "image",
        "copy",
        "maven_module",
        "maven_parent",
        "spring_profile",
        "compose_override",
    ]
    source_artifact: str
    source_option: str | None  # None for naming-convention references
    raw: str
    target_path: str | None  # normalized project-relative path; None for images
    target_artifact: str | None  # None if external, not an artifact, or unresolvable
    note: str | None = None


class Inventory(BaseModel):
    root: str
    artifacts: list[Artifact]
    options: list[Option]
    references: list[Reference]


class ExtractedDependency(BaseModel):
    """One dependency, in the same format as the ground truth."""

    left_artifact: str = Field(description="Artifact path exactly as listed in the inventory.")
    left_option: str = Field(description="Option key exactly as listed in the inventory.")
    left_value: str | None = Field(description="Value of the option; null if the option is absent.")
    right_artifact: str = Field(description="Artifact path exactly as listed in the inventory.")
    right_option: str = Field(description="Option key exactly as listed in the inventory.")
    right_value: str | None = Field(
        description="Value of the option; null if the option is absent."
    )
    dependency_form: str = Field(description="Id of the dependency form, e.g. ValueDependency.")
    comparison_operator: str | None = Field(
        description="For value dependencies: =, !=, <, <=, >, >=; otherwise null."
    )
    rationale: str = Field(description="Why the two options depend on each other.")


class ExtractionResult(BaseModel):
    dependencies: list[ExtractedDependency]
