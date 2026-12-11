from abc import ABC, abstractmethod


class Scorer(ABC):
    """Scoring extension point. Ranking is called only after hard filters and deduplication."""
    @abstractmethod
    def score(self, opportunity):
        raise NotImplementedError


class AIScorer(Scorer):
    """Optional model-backed scorer seam; implement score() to connect a chosen AI service."""
    pass


class KeywordScorer(Scorer):
    def __init__(self, keywords):
        self.keywords = [word.casefold() for word in keywords]

    def score(self, opportunity):
        text = f"{opportunity.title} {opportunity.description}".casefold()
        return round(sum(word in text for word in self.keywords) / max(1, len(self.keywords)), 3)
