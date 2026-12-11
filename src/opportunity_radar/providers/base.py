from abc import ABC, abstractmethod


class CompanyProvider(ABC):
    name = "provider"
    @abstractmethod
    def search(self, query):
        """Return normalized Company objects."""


class OpportunityProvider(ABC):
    name = "provider"
    @abstractmethod
    def search(self, query):
        """Return normalized Opportunity objects."""


class NotConfiguredProvider(OpportunityProvider):
    def __init__(self, name):
        self.name = name
    def search(self, query):
        return []
