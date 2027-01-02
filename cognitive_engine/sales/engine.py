"""Sales Tracking engine: CSV/XLSX/JSON/Gmail ingestion, funnel metrics, and ML anomaly insights."""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import threading
import uuid
from typing import Any

import numpy as np

from cognitive_engine.sales.models import SalesInsight, SalesRecord, ensure_sales_tables


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


_DEFAULT_SALES_PATH = _pai_root() / "memory" / "sales_state.json"

_ORDER_MAIL_RE = re.compile(r"\b(order|invoice|payment\s+received|receipt|paid|subscription|payout)\b", re.I)
_AMOUNT_RE = re.compile(r"(USD|INR|EUR|GBP|\$|₹|€|£)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)


def extract_order_from_email(sender: str, subject: str, body: str) -> dict[str, Any] | None:
    """Extract real order amount & currency from payment/invoice email text."""
    blob = f"{subject}\n{body}"
    if not _ORDER_MAIL_RE.search(blob):
        return None
    m = _AMOUNT_RE.search(blob)
    if not m:
        return None
    sym = m.group(1).upper()
    cur_map = {"$": "USD", "₹": "INR", "€": "EUR", "£": "GBP"}
    currency = cur_map.get(sym, sym)
    try:
        amount = float(m.group(2).replace(",", ""))
    except ValueError:
        return None
    if amount <= 0:
        return None
    cust = (sender or "Email Customer").split("<", 1)[0].strip() or "Email Customer"
    return {
        "customer": cust[:120],
        "product": (subject or "Order Receipt")[:150],
        "amount": round(amount, 2),
        "currency": currency,
        "channel": "email",
        "stage": "won",
        "source": "gmail",
    }


class SalesIntelligenceEngine:
    """Handles ledger ingestion, pipeline stats, IsolationForest anomalies, and executive briefs."""

    def __init__(
        self,
        *,
        state_path: Path | None = None,
        sync_postgres: bool = True,
        database_url: str | None = None,
    ):
        self._path = state_path or _DEFAULT_SALES_PATH
        self._sync_pg = bool(sync_postgres)
        self._db_url = database_url
        self._lock = threading.RLock()
        self._tables_ready = False

    def _pg_ready(self) -> bool:
        if not self._sync_pg:
            return False
        if not self._tables_ready:
            self._tables_ready = ensure_sales_tables(self._db_url)
        return self._tables_ready

    def _pg_url(self) -> str:
        from visual_engine.config import get_config
        return self._db_url or get_config().postgres_url

    def _load(self) -> dict[str, Any]:
        with self._lock:
            if not self._path.exists():
                return {"records": [], "insights": []}
            try:
                d = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    d.setdefault("records", [])
                    d.setdefault("insights", [])
                    return d
            except Exception:
                pass
            return {"records": [], "insights": []}

    def _save(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    def record_sale(
        self,
        amount: float,
        *,
        product: str = "Product",
        customer: str = "Customer",
        channel: str = "direct",
        stage: str = "won",
        currency: str = "USD",
        deal_date: str = "",
        source: str = "manual",
    ) -> dict[str, Any]:
        rid = f"sale_{uuid.uuid4().hex[:10]}"
        d_str = (deal_date or datetime.now().strftime("%Y-%m-%d")).strip()[:24]
        rec = {
            "id": rid,
            "deal_date": d_str,
            "customer": (customer or "Customer").strip()[:120],
            "product": (product or "Product").strip()[:150],
            "channel": (channel or "direct").strip().lower()[:48],
            "currency": (currency or "USD").strip().upper()[:12],
            "amount": round(float(amount), 2),
            "stage": (stage or "won").strip().lower()[:32],
            "source": source,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        state = self._load()
        state["records"].insert(0, rec)
        self._save(state)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    db.add(SalesRecord(
                        id=rec["id"],
                        deal_date=rec["deal_date"],
                        customer=rec["customer"],
                        product=rec["product"],
                        channel=rec["channel"],
                        currency=rec["currency"],
                        amount=rec["amount"],
                        stage=rec["stage"],
                        source=rec["source"],
                    ))
            except Exception:
                pass
        return rec

    def _row_to_sale(self, row: dict[str, Any], source: str) -> dict[str, Any] | None:
        low = {str(k).strip().lower(): row[k] for k in row if k is not None}
        amt_raw = low.get("amount") or low.get("revenue") or low.get("total") or low.get("price") or 0
        try:
            amt = float(str(amt_raw).replace(",", "").replace("$", "").replace("₹", "").strip())
        except Exception:
            return None
        return self.record_sale(
            amt,
            product=str(low.get("product") or low.get("sku") or low.get("item") or "Product"),
            customer=str(low.get("customer") or low.get("client") or low.get("buyer") or "Customer"),
            channel=str(low.get("channel") or low.get("platform") or low.get("source") or "direct"),
            stage=str(low.get("stage") or low.get("status") or "won"),
            currency=str(low.get("currency") or "USD"),
            deal_date=str(low.get("deal_date") or low.get("date") or low.get("order_date") or "")[:10],
            source=source,
        )

    def ingest_file(self, file_path: str) -> dict[str, Any]:
        p = Path(file_path).expanduser()
        if not p.is_file():
            return {"ok": False, "imported": 0, "message": f"Sales file not found: {file_path}"}
        ext = p.suffix.lower()
        count = 0
        if ext == ".csv":
            with p.open("r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    if self._row_to_sale(row, source="csv"):
                        count += 1
        elif ext == ".json":
            raw = json.loads(p.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else (raw.get("records") or [])
            for row in items:
                if isinstance(row, dict) and self._row_to_sale(row, source="json"):
                    count += 1
        elif ext in (".xlsx", ".xls"):
            import pandas as pd
            df = pd.read_excel(p)
            for row in df.to_dict(orient="records"):
                if self._row_to_sale(row, source="xlsx"):
                    count += 1
        else:
            return {"ok": False, "imported": 0, "message": f"Unsupported ledger format {ext!r}."}
        return {"ok": True, "imported": count, "message": f"Imported {count} sales record(s) from {p.name}."}

    def sync_gmail_receipts(self, max_results: int = 10) -> dict[str, Any]:
        try:
            from core import gmail_channel as gc
            svc = gc.get_gmail_service(interactive_auth=False)
            res = svc.users().messages().list(
                userId="me", q="newer_than:14d (invoice OR order OR receipt OR payment)", maxResults=max_results
            ).execute()
            imported = 0
            for it in (res.get("messages") or []):
                mid = str(it.get("id") or "")
                if not mid:
                    continue
                full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
                payload = full.get("payload") or {}
                hdrs = gc._headers_map(payload.get("headers") or [])
                parsed = extract_order_from_email(
                    hdrs.get("from", ""),
                    hdrs.get("subject", ""),
                    gc._extract_plain_body(payload) or str(full.get("snippet") or ""),
                )
                if parsed:
                    self.record_sale(**parsed)
                    imported += 1
            return {"ok": True, "imported": imported, "message": f"Synced {imported} sales receipt(s) from Gmail."}
        except Exception as e:
            return {"ok": False, "imported": 0, "message": f"Gmail sales sync unavailable: {e}"}

    def generate_insights(self, *, persist: bool = True) -> dict[str, Any]:
        state = self._load()
        rows = state.get("records", [])
        if not rows:
            return {
                "has_data": False,
                "total_revenue": 0.0,
                "deal_count": 0,
                "aov": 0.0,
                "win_rate_pct": 0.0,
                "growth_pct": 0.0,
                "daily_series": [],
                "anomalies": [],
                "insights": [],
                "summary": "No sales records imported yet. Import a CSV/XLSX/JSON ledger or record deals first.",
            }

        by_stage: dict[str, int] = defaultdict(int)
        by_channel: dict[str, float] = defaultdict(float)
        by_product: dict[str, float] = defaultdict(float)
        by_day: dict[str, float] = defaultdict(float)
        won_amounts: list[float] = []
        currency = str(rows[0].get("currency") or "USD")

        for r in rows:
            st = str(r.get("stage") or "won").lower()
            amt = float(r.get("amount") or 0.0)
            by_stage[st] += 1
            if st == "won":
                won_amounts.append(amt)
                by_channel[str(r.get("channel") or "direct")] += amt
                by_product[str(r.get("product") or "Product")] += amt
                by_day[str(r.get("deal_date") or "")] += amt
            elif st == "refunded":
                by_day[str(r.get("deal_date") or "")] -= amt

        total_rev = round(sum(won_amounts), 2)
        deal_cnt = len(won_amounts)
        aov = round(total_rev / deal_cnt, 2) if deal_cnt else 0.0
        total_funnel = sum(by_stage.values())
        win_rate = round((by_stage["won"] / total_funnel) * 100.0, 1) if total_funnel else 0.0

        daily_sorted = sorted((d, round(v, 2)) for d, v in by_day.items() if d)
        growth_pct = 0.0
        if len(daily_sorted) >= 2:
            mid = max(1, len(daily_sorted) // 2)
            first_half = sum(v for _, v in daily_sorted[:mid])
            second_half = sum(v for _, v in daily_sorted[mid:])
            if first_half > 0:
                growth_pct = round(((second_half - first_half) / first_half) * 100.0, 1)

        # ML anomaly detection on daily revenue & deal sizes
        anomalies: list[dict[str, Any]] = []
        if len(daily_sorted) >= 6:
            try:
                from sklearn.ensemble import IsolationForest
                vals = np.array([v for _, v in daily_sorted], dtype=float).reshape(-1, 1)
                preds = IsolationForest(contamination=0.18, random_state=42).fit_predict(vals)
                mean_v = float(np.mean(vals))
                for (day, val), lbl in zip(daily_sorted, preds):
                    if lbl == -1:
                        kind = "spike" if val >= mean_v else "drop"
                        anomalies.append({"date": day, "amount": val, "kind": kind, "baseline_avg": round(mean_v, 2)})
            except Exception:
                pass

        top_channel = max(by_channel.items(), key=lambda kv: kv[1])[0] if by_channel else "none"
        top_product = max(by_product.items(), key=lambda kv: kv[1])[0] if by_product else "none"

        insights: list[dict[str, Any]] = [
            {
                "id": f"ins_{uuid.uuid4().hex[:8]}",
                "severity": "info",
                "headline": f"Net won revenue: {currency} {total_rev:,.2f} across {deal_cnt} deals (AOV {aov:,.2f}).",
                "detail": f"Top channel: {top_channel} | Top product: {top_product} | Win rate: {win_rate}%.",
            },
            {
                "id": f"ins_{uuid.uuid4().hex[:8]}",
                "severity": "opportunity" if growth_pct >= 0 else "anomaly",
                "headline": f"Period velocity is {'+' if growth_pct >= 0 else ''}{growth_pct:.1f}% across {len(daily_sorted)} active day(s).",
                "detail": "Trend compares earlier half against latest half of recorded ledger dates.",
            },
        ]
        for an in anomalies[:3]:
            insights.append({
                "id": f"ins_{uuid.uuid4().hex[:8]}",
                "severity": "anomaly",
                "headline": f"Revenue {an['kind']} detected on {an['date']}: {currency} {an['amount']:,.2f} (avg {an['baseline_avg']:,.2f}).",
                "detail": "Flagged automatically by IsolationForest anomaly detector.",
            })

        if persist:
            state["insights"] = (insights + state.get("insights", []))[:30]
            self._save(state)
            if self._pg_ready():
                try:
                    from visual_engine.db.session import session_scope
                    with session_scope(self._pg_url()) as db:
                        for ins in insights:
                            db.add(SalesInsight(
                                id=ins["id"],
                                period=f"{daily_sorted[0][0]}..{daily_sorted[-1][0]}" if daily_sorted else "all",
                                severity=ins["severity"],
                                headline=ins["headline"],
                                detail=ins["detail"],
                                metrics_json={"total_revenue": total_rev, "growth_pct": growth_pct},
                            ))
                except Exception:
                    pass

        summary = (
            f"Revenue: {currency} {total_rev:,.2f} ({deal_cnt} won / {total_funnel} total, "
            f"Win {win_rate}%, Growth {growth_pct:+.1f}%). Top: {top_product} via {top_channel}."
            + (f" Alerts: {len(anomalies)} anomaly day(s)." if anomalies else "")
        )
        return {
            "has_data": True,
            "currency": currency,
            "total_revenue": total_rev,
            "deal_count": deal_cnt,
            "aov": aov,
            "win_rate_pct": win_rate,
            "growth_pct": growth_pct,
            "top_channel": top_channel,
            "top_product": top_product,
            "by_channel": {k: round(v, 2) for k, v in by_channel.items()},
            "by_stage": dict(by_stage),
            "daily_series": daily_sorted,
            "anomalies": anomalies,
            "insights": insights,
            "summary": summary,
        }
