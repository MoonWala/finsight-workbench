from abc import ABC, abstractmethod
from datetime import date

from finsight_core.contracts import Capability, Observation


class NotSupportedError(NotImplementedError):
    """The provider does not implement the requested capability."""


class DataProvider(ABC):
    @abstractmethod
    def capabilities(self) -> frozenset[Capability]:
        ...

    @abstractmethod
    def get_financials(
        self, entity_id: str, start: date, end: date, as_of: date
    ) -> tuple[Observation, ...]:
        ...

    def get_company_info(self, entity_id: str):
        raise NotSupportedError(Capability.COMPANY)

    def get_market_data(self, entity_id: str, start: date, end: date):
        raise NotSupportedError(Capability.MARKET)

    def get_industry_data(self, industry_id: str, metric_id: str, start: date, end: date):
        raise NotSupportedError(Capability.INDUSTRY)

    def search_documents(self, query: str, filters: dict):
        raise NotSupportedError(Capability.DOCUMENTS)
