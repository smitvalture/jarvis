"""Invoice generator: create, list, and export professional invoices."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_INVOICES_DIR = DATA_DIR / "invoices"


def _invoices_dir() -> Path:
    _INVOICES_DIR.mkdir(parents=True, exist_ok=True)
    return _INVOICES_DIR


def _next_number() -> str:
    existing = list(_invoices_dir().glob("INV-*.json"))
    nums = []
    for f in existing:
        try:
            nums.append(int(f.stem.split("-")[1]))
        except (IndexError, ValueError):
            pass
    n = max(nums, default=0) + 1
    return f"INV-{n:04d}"


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------

class LineItem(Args):
    description: str = Field(..., min_length=1, max_length=200)
    quantity: float = Field(1, gt=0)
    unit_price: float = Field(..., gt=0)


class InvoiceCreateArgs(Args):
    client_name: str = Field(..., min_length=1, max_length=200, description="Client / company name")
    client_email: str = Field("", max_length=200, description="Client email (optional)")
    items: list[LineItem] = Field(..., min_length=1, max_length=50, description="Line items")
    currency: str = Field("INR", max_length=5, description="Currency code (INR, USD, EUR, etc.)")
    tax_percent: float = Field(0, ge=0, le=100, description="Tax percentage to apply")
    notes: str = Field("", max_length=500, description="Additional notes or payment terms")
    due_days: int = Field(30, ge=0, le=365, description="Payment due in N days")


@tool("invoice_create", "Generate a professional invoice with line items, tax, and totals.",
      InvoiceCreateArgs, Tier.T0,
      summary=lambda a: f"Invoice for {a.client_name}")
async def invoice_create(a: InvoiceCreateArgs) -> dict:
    inv_num = _next_number()
    created = time.strftime("%Y-%m-%d")
    subtotal = sum(item.quantity * item.unit_price for item in a.items)
    tax = round(subtotal * a.tax_percent / 100, 2)
    total = round(subtotal + tax, 2)

    invoice: dict[str, Any] = {
        "invoice_number": inv_num,
        "status": "draft",
        "created": created,
        "due_date": time.strftime("%Y-%m-%d", time.localtime(time.time() + a.due_days * 86400)),
        "client": {"name": a.client_name, "email": a.client_email},
        "items": [{"description": i.description, "qty": i.quantity,
                    "unit_price": i.unit_price, "total": round(i.quantity * i.unit_price, 2)}
                   for i in a.items],
        "currency": a.currency,
        "subtotal": round(subtotal, 2),
        "tax_percent": a.tax_percent,
        "tax": tax,
        "total": total,
        "notes": a.notes,
    }

    path = _invoices_dir() / f"{inv_num}.json"
    path.write_text(json.dumps(invoice, ensure_ascii=False, indent=2), "utf-8")

    html_path = _invoices_dir() / f"{inv_num}.html"
    html_path.write_text(_render_html(invoice), "utf-8")

    return {"invoice": invoice, "json_path": str(path), "html_path": str(html_path)}


# ---------------------------------------------------------------------------
# List / get
# ---------------------------------------------------------------------------

class InvoiceListArgs(Args):
    status: str | None = Field(None, description="Filter by status: draft, sent, paid")


@tool("invoice_list", "List all invoices, optionally filtered by status.",
      InvoiceListArgs, Tier.T0, summary=lambda a: f"Invoices{f' ({a.status})' if a.status else ''}")
async def invoice_list(a: InvoiceListArgs) -> dict:
    invoices = []
    for f in sorted(_invoices_dir().glob("INV-*.json")):
        try:
            inv = json.loads(f.read_text("utf-8"))
            if a.status and inv.get("status") != a.status:
                continue
            invoices.append({
                "number": inv["invoice_number"],
                "client": inv["client"]["name"],
                "total": inv["total"],
                "currency": inv["currency"],
                "status": inv["status"],
                "created": inv["created"],
            })
        except Exception:
            continue
    return {"invoices": invoices, "count": len(invoices)}


class InvoiceGetArgs(Args):
    invoice_number: str = Field(..., pattern=r"^INV-\d+$", description="Invoice number (e.g. INV-0001)")


@tool("invoice_get", "Retrieve full details of an invoice.",
      InvoiceGetArgs, Tier.T0, summary=lambda a: f"Get {a.invoice_number}")
async def invoice_get(a: InvoiceGetArgs) -> dict:
    path = _invoices_dir() / f"{a.invoice_number}.json"
    if not path.exists():
        raise ToolError(f"Invoice {a.invoice_number} not found.")
    return json.loads(path.read_text("utf-8"))


# ---------------------------------------------------------------------------
# Update status
# ---------------------------------------------------------------------------

class InvoiceStatusArgs(Args):
    invoice_number: str = Field(..., pattern=r"^INV-\d+$", description="Invoice number")
    status: str = Field(..., description="New status: draft, sent, paid, overdue, cancelled")


@tool("invoice_update_status", "Update the status of an invoice (draft → sent → paid).",
      InvoiceStatusArgs, Tier.T0,
      summary=lambda a: f"{a.invoice_number} → {a.status}")
async def invoice_update_status(a: InvoiceStatusArgs) -> dict:
    path = _invoices_dir() / f"{a.invoice_number}.json"
    if not path.exists():
        raise ToolError(f"Invoice {a.invoice_number} not found.")
    inv = json.loads(path.read_text("utf-8"))
    inv["status"] = a.status
    path.write_text(json.dumps(inv, ensure_ascii=False, indent=2), "utf-8")
    return {"updated": inv["invoice_number"], "status": a.status}


# ---------------------------------------------------------------------------
# HTML renderer
# ---------------------------------------------------------------------------

def _render_html(inv: dict[str, Any]) -> str:
    rows = ""
    for item in inv["items"]:
        rows += (
            f"<tr><td>{item['description']}</td>"
            f"<td style='text-align:right'>{item['qty']}</td>"
            f"<td style='text-align:right'>{inv['currency']} {item['unit_price']:,.2f}</td>"
            f"<td style='text-align:right'>{inv['currency']} {item['total']:,.2f}</td></tr>\n"
        )
    bg_map = {"draft": "#fef3c7", "sent": "#dbeafe", "paid": "#d1fae5", "overdue": "#fee2e2"}
    fg_map = {"draft": "#92400e", "sent": "#1e40af", "paid": "#065f46", "overdue": "#991b1b"}
    badge_bg = bg_map.get(inv["status"], "#f1f5f9")
    badge_fg = fg_map.get(inv["status"], "#475569")
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{inv['invoice_number']}</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:800px;margin:40px auto;padding:20px;color:#1a1a1a}}
h1{{color:#2563eb;margin-bottom:4px}}
.meta{{display:flex;justify-content:space-between;margin:20px 0;padding:16px;background:#f8fafc;border-radius:8px}}
.meta div{{line-height:1.6}}
table{{width:100%;border-collapse:collapse;margin:20px 0}}
th{{background:#1e293b;color:#fff;padding:10px 12px;text-align:left}}
td{{padding:10px 12px;border-bottom:1px solid #e2e8f0}}
.totals{{text-align:right;margin-top:20px}}
.totals .total{{font-size:1.4em;font-weight:700;color:#2563eb}}
.notes{{margin-top:30px;padding:16px;background:#fefce8;border-radius:8px;font-size:0.9em}}
.badge{{display:inline-block;padding:3px 10px;border-radius:12px;font-size:0.8em;font-weight:600;
  background:{badge_bg};color:{badge_fg}}}
</style></head><body>
<h1>INVOICE</h1>
<p><strong>{inv['invoice_number']}</strong> <span class="badge">{inv['status'].upper()}</span></p>
<div class="meta">
  <div><strong>Bill To</strong><br>{inv['client']['name']}<br>{inv['client'].get('email','')}</div>
  <div><strong>Date:</strong> {inv['created']}<br><strong>Due:</strong> {inv['due_date']}</div>
</div>
<table><thead><tr><th>Description</th><th style="text-align:right">Qty</th>
<th style="text-align:right">Unit Price</th><th style="text-align:right">Amount</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="totals">
  <p>Subtotal: {inv['currency']} {inv['subtotal']:,.2f}</p>
  <p>Tax ({inv['tax_percent']}%): {inv['currency']} {inv['tax']:,.2f}</p>
  <p class="total">Total: {inv['currency']} {inv['total']:,.2f}</p>
</div>
{'<div class="notes"><strong>Notes:</strong> ' + inv['notes'] + '</div>' if inv['notes'] else ''}
</body></html>"""
