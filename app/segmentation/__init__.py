"""Segmentation engine — manual filters and smart queries."""
from .filters import build_manual_filter_query, FilterParams
from .smart_queries import SMART_QUERIES, run_smart_query

__all__ = [
    "build_manual_filter_query",
    "FilterParams",
    "SMART_QUERIES",
    "run_smart_query",
]
