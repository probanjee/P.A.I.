"""Unified Social Media Management engine across Instagram/Facebook, LinkedIn/X, YouTube & Local Studio."""
from cognitive_engine.social.engine import SocialMediaEngine, SUPPORTED_PLATFORMS
from cognitive_engine.social.models import (
    SocialCampaign,
    SocialMetricRecord,
    SocialPost,
    ensure_social_tables,
)

__all__ = [
    "SUPPORTED_PLATFORMS",
    "SocialCampaign",
    "SocialMediaEngine",
    "SocialMetricRecord",
    "SocialPost",
    "ensure_social_tables",
]
