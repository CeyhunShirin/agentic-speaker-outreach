"""External service adapters for the AI Summit application."""

import logging

# httpx logs every request URL at INFO. Those URLs carry candidate names, so
# keep them out of the API and Celery logs (the worker runs at INFO).
logging.getLogger("httpx").setLevel(logging.WARNING)

from .ai import (
    AIService,
    CandidateScore,
    DraftMessage,
    QualityReview,
    ReplyClassification,
    ReplyDisposition,
)
from .apollo import (
    ApolloAccessError,
    ApolloEnrichmentRequest,
    ApolloPerson,
    ApolloSearchRequest,
    ApolloSearchResult,
    ApolloService,
)
from .outlook import (
    DeltaPage,
    GraphSubscription,
    OutlookAddress,
    OutlookConfigurationError,
    OutlookDraftRequest,
    OutlookMessage,
    OutlookService,
)
from .gmail import GmailConfigurationError, GmailService
from .hunter import FoundEmail, HunterError, HunterService

__all__ = [
    "AIService",
    "ApolloAccessError",
    "ApolloEnrichmentRequest",
    "ApolloPerson",
    "ApolloSearchRequest",
    "ApolloSearchResult",
    "ApolloService",
    "CandidateScore",
    "DeltaPage",
    "DraftMessage",
    "FoundEmail",
    "GmailConfigurationError",
    "GmailService",
    "GraphSubscription",
    "HunterError",
    "HunterService",
    "OutlookAddress",
    "OutlookConfigurationError",
    "OutlookDraftRequest",
    "OutlookMessage",
    "OutlookService",
    "QualityReview",
    "ReplyClassification",
    "ReplyDisposition",
]
