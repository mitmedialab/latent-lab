from typing import List, Optional

from sqlalchemy.orm import Session

from .database import ConceptProjection, ConceptProjectionVariant
from .base_table import BaseTable


CONCEPT_STATUSES = ("pending", "processing", "ready", "failed")
CONCEPT_SOURCES = ("auto_seeded", "user_defined")


class ConceptProjectionTable(BaseTable):
    def __init__(self):
        super().__init__(ConceptProjection)

    def get_by_dataset(self, db: Session, dataset_id: int) -> List[ConceptProjection]:
        return (
            db.query(ConceptProjection)
              .filter(ConceptProjection.dataset_id == dataset_id)
              .order_by(ConceptProjection.created_at.asc())
              .all()
        )

    def get_by_dataset_and_name(
        self, db: Session, dataset_id: int, name: str
    ) -> Optional[ConceptProjection]:
        return (
            db.query(ConceptProjection)
              .filter(
                  ConceptProjection.dataset_id == dataset_id,
                  ConceptProjection.name == name,
              )
              .first()
        )

    def set_status(
        self,
        db: Session,
        concept: ConceptProjection,
        status: str,
        error_message: Optional[str] = None,
    ) -> None:
        if status not in CONCEPT_STATUSES:
            raise ValueError(f"invalid status {status!r}; expected one of {CONCEPT_STATUSES}")
        concept.status = status
        if error_message is not None:
            concept.error_message = error_message
        elif status != "failed":
            # clear stale error on any non-failure transition
            concept.error_message = None


class ConceptProjectionVariantTable(BaseTable):
    def __init__(self):
        super().__init__(ConceptProjectionVariant)

    def get_for_concept(
        self, db: Session, concept_projection_id: int
    ) -> List[ConceptProjectionVariant]:
        return (
            db.query(ConceptProjectionVariant)
              .filter(ConceptProjectionVariant.concept_projection_id == concept_projection_id)
              .order_by(ConceptProjectionVariant.k.asc())
              .all()
        )

    def get_by_reducer_id(
        self, db: Session, reducer_id: int
    ) -> Optional[ConceptProjectionVariant]:
        return (
            db.query(ConceptProjectionVariant)
              .filter(ConceptProjectionVariant.reducer_id == reducer_id)
              .first()
        )
