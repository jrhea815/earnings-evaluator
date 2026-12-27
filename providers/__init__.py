"""Market-data providers. Plain Python, no Streamlit imports."""
from providers.base import DataError, MarketData
from providers.registry import get_provider

__all__ = ["DataError", "MarketData", "get_provider"]
