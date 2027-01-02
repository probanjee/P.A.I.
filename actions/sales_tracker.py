"""Sales Tracking & Automated Insights action tool."""
from __future__ import annotations

from cognitive_engine.sales.engine import SalesIntelligenceEngine


def sales_tracker(
    parameters: dict,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "insights").strip().lower()

    if security_manager is not None:
        ok_sec, sec_msg = security_manager.is_tool_allowed("sales_tracker")
        if not ok_sec:
            return sec_msg

    eng = SalesIntelligenceEngine()

    if action == "record_sale":
        amt = params.get("amount")
        if amt is None:
            return "Provide 'amount' to record a sale."
        rec = eng.record_sale(
            float(amt),
            product=str(params.get("product") or "Product"),
            customer=str(params.get("customer") or "Customer"),
            channel=str(params.get("channel") or "direct"),
            stage=str(params.get("stage") or "won"),
            currency=str(params.get("currency") or "USD"),
            deal_date=str(params.get("deal_date") or ""),
        )
        if player and hasattr(player, "write_log"):
            player.write_log(f"[Sales] Recorded {rec['currency']} {rec['amount']:.2f} ({rec['product']})")
        return f"Recorded {rec['stage']} deal {rec['id']}: {rec['currency']} {rec['amount']:.2f} for {rec['product']}."

    if action == "ingest_file":
        fp = str(params.get("file_path") or "").strip()
        if not fp:
            return "Provide 'file_path' (.csv, .xlsx, or .json) to ingest."
        res = eng.ingest_file(fp)
        return str(res.get("message") or res)

    if action == "sync_gmail":
        res = eng.sync_gmail_receipts()
        return str(res.get("message") or res)

    if action in ("insights", "summary"):
        out = eng.generate_insights(persist=True)
        return str(out.get("summary") or out)

    return f"Unknown sales_tracker action: {action!r}"


TOOL = {
    "name": "sales_tracker",
    "version": "2.0.0",
    "security_tier": "creator",
    "description": (
        "Track sales pipeline & revenue from CSV/XLSX/JSON ledgers or Gmail receipts, "
        "detect ML revenue anomalies (IsolationForest), and surface automatic growth insights."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["insights", "summary", "record_sale", "ingest_file", "sync_gmail"],
                "description": "Sales action to run.",
            },
            "amount": {"type": "NUMBER"},
            "product": {"type": "STRING"},
            "customer": {"type": "STRING"},
            "channel": {"type": "STRING"},
            "stage": {"type": "STRING", "enum": ["lead", "qualified", "won", "refunded"]},
            "currency": {"type": "STRING"},
            "deal_date": {"type": "STRING", "description": "YYYY-MM-DD"},
            "file_path": {"type": "STRING"},
        },
        "required": ["action"],
    },
    "handler": sales_tracker,
}
