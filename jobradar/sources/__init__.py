"""Source adapters for Indonesian job portals."""

from jobradar.sources.base import BaseSource, FetchResult, Pagination
from jobradar.sources.generic import (
    ENGINES,
    HtmlSource,
    JsonSource,
    NextDataSource,
    build_source,
)

__all__ = [
    "ENGINES",
    "BaseSource",
    "FetchResult",
    "HtmlSource",
    "JsonSource",
    "NextDataSource",
    "Pagination",
    "build_source",
]
