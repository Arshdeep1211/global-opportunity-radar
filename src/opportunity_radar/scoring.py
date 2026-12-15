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
        self.keywords = list(dict.fromkeys(word.strip().casefold() for word in keywords if word.strip()))

    def matched_keywords(self, opportunity):
        field = opportunity.get if isinstance(opportunity, dict) else lambda key, default="": getattr(opportunity, key, default)
        text = f"{field('title', '')} {field('description', '')}".casefold()
        return [word for word in self.keywords if word in text]

    def score(self, opportunity):
        return round(len(self.matched_keywords(opportunity)) / max(1, len(self.keywords)), 3)
