"""Extension contract for a future fabrication/installation algorithm."""
from typing import Literal, Protocol

from app.domain.models import Pipeline

Classification = Literal['unknown', 'shop', 'field']


class WeldClassifier(Protocol):
    def classify(self, pipeline: Pipeline, welds: list[dict]) -> dict[str, Classification]:
        """Return stable weld_id -> classification; never renumber welds."""
        ...


class PendingClassifier:
    def classify(self, pipeline: Pipeline, welds: list[dict]) -> dict[str, Classification]:
        return {}  # No classification is guessed until an algorithm is connected.
