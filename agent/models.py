from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=4000)]
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
Iri = Annotated[str, Field(pattern=r'^https?://[^\s<>"{}|\\^`]+$')]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Chunk(Model):
    id: Id
    document_id: Id
    source: Text
    page: int | None = Field(default=None, ge=1)
    text: Annotated[str, Field(min_length=1, max_length=12000)]


class Asset(Model):
    id: Id
    kind: Literal["cad", "image"]
    document_file_id: Id
    revision: Text
    label: Text
    node_id: Text | None = None
    # Image coordinates are normalized [x, y, width, height].
    bbox: tuple[float, float, float, float] | None = None

    @model_validator(mode="after")
    def selector(self):
        if self.kind == "cad" and (not self.node_id or self.bbox is not None):
            raise ValueError("CAD assets require node_id and cannot have bbox")
        if self.kind == "image":
            if self.node_id is not None:
                raise ValueError("Images cannot have node_id")
            if self.bbox is not None:
                x, y, w, h = self.bbox
                if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x and 0 < h <= 1 - y):
                    raise ValueError("bbox must fit within normalized image bounds")
        return self


class Evidence(Model):
    chunk_id: Id
    quote: Text


class Grounded(Model):
    evidence: list[Evidence] = Field(min_length=1, max_length=10)


class ClassProposal(Grounded):
    iri: Iri
    parent_iri: Iri
    label_ko: Text
    label_en: Text
    definition: Text


class RelationProposal(Grounded):
    iri: Iri
    label_ko: Text
    definition: Text
    domain_iri: Iri
    range_iri: Iri


class Entity(Grounded):
    id: Id
    label: Text
    class_iri: Iri


class Fact(Grounded):
    subject_id: Id
    relation_iri: Iri
    object_id: Id


class AssetLink(Grounded):
    entity_id: Id
    asset_id: Id


class Draft(Model):
    classes: list[ClassProposal] = Field(default_factory=list, max_length=80)
    relations: list[RelationProposal] = Field(default_factory=list, max_length=80)
    entities: list[Entity] = Field(default_factory=list, max_length=200)
    facts: list[Fact] = Field(default_factory=list, max_length=300)
    asset_links: list[AssetLink] = Field(default_factory=list, max_length=200)
    notes: list[Text] = Field(default_factory=list, max_length=30)


class Review(Model):
    decision: Literal["accept", "reject"]
    reviewer: Text
    note: Text
