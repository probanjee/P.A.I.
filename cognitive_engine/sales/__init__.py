"""Sales Tracking & Automated Anomaly/Velocity Insights Engine."""
from cognitive_engine.sales.engine import SalesIntelligenceEngine, extract_order_from_email
from cognitive_engine.sales.models import SalesInsight, SalesRecord, ensure_sales_tables

__all__ = [
    "SalesInsight",
    "SalesIntelligenceEngine",
    "SalesRecord",
    "ensure_sales_tables",
    "extract_order_from_email",
]
