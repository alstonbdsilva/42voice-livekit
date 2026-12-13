"""The 42Voice invoice as a one-page A4 PDF, written without any PDF library.

Only what an invoice needs: filled and stroked shapes (including rounded ones,
so the logo is drawn as crisp vectors) and text in the two built-in Helvetica
fonts, so nothing has to be embedded. Text outside Latin-1 is shown as ``?``
rather than breaking the file.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

PAGE_W, PAGE_H = 595, 842  # A4 in points
MARGIN = 40
RIGHT = PAGE_W - MARGIN


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    return tuple(int(hex_colour[i : i + 2], 16) / 255 for i in (0, 2, 4))


# Brand colours taken from the 42Voice logo.
NAVY = _rgb("0D1420")
TEAL = _rgb("3DDBB8")
BLUE = _rgb("2F8FE0")
# Supporting neutrals and tints for body text and panels.
INK = _rgb("101828")
MUTED = _rgb("667085")
BORDER = _rgb("E4E7EC")
PANEL = _rgb("F7F9FC")
TINT = _rgb("E9FBF6")
TEAL_DARK = _rgb("0F766E")
ON_NAVY = _rgb("B7C0CF")
WHITE = (1.0, 1.0, 1.0)

# Helvetica advance widths (1/1000 em) for ASCII 32..126.
_WIDTHS = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]

# Helvetica-Bold, same range.
_BOLD_WIDTHS = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
]

_KAPPA = 0.5523  # Bezier handle length for a quarter circle


def text_width(text: str, size: float, bold: bool = False) -> float:
    widths = _BOLD_WIDTHS if bold else _WIDTHS
    total = sum(widths[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text)
    return total * size / 1000


def fit(text: str, size: float, max_width: float, bold: bool = False) -> str:
    """Shorten ``text`` with "..." so it never runs into the next column."""
    text = str(text)
    if text_width(text, size, bold) <= max_width:
        return text
    while text and text_width(text + "...", size, bold) > max_width:
        text = text[:-1]
    return text + "..."


def _escape(text: str) -> str:
    text = text.encode("latin-1", "replace").decode("latin-1")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _colour(c: tuple, op: str) -> str:
    return f"{c[0]:.3f} {c[1]:.3f} {c[2]:.3f} {op}"


class _Page:
    def __init__(self) -> None:
        self.ops: list[str] = []

    def rect(self, x: float, y: float, w: float, h: float, fill: tuple) -> None:
        self.ops.append(f"{_colour(fill, 'rg')} {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def round_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r: float,
        fill: tuple | None = None,
        stroke: tuple | None = None,
        width: float = 1.0,
    ) -> None:
        r = max(0.0, min(r, w / 2, h / 2))
        k = r * _KAPPA
        path = (
            f"{x + r:.2f} {y:.2f} m {x + w - r:.2f} {y:.2f} l "
            f"{x + w - r + k:.2f} {y:.2f} {x + w:.2f} {y + r - k:.2f} {x + w:.2f} {y + r:.2f} c "
            f"{x + w:.2f} {y + h - r:.2f} l "
            f"{x + w:.2f} {y + h - r + k:.2f} {x + w - r + k:.2f} {y + h:.2f} {x + w - r:.2f} {y + h:.2f} c "
            f"{x + r:.2f} {y + h:.2f} l "
            f"{x + r - k:.2f} {y + h:.2f} {x:.2f} {y + h - r + k:.2f} {x:.2f} {y + h - r:.2f} c "
            f"{x:.2f} {y + r:.2f} l "
            f"{x:.2f} {y + r - k:.2f} {x + r - k:.2f} {y:.2f} {x + r:.2f} {y:.2f} c h"
        )
        if fill is not None:
            self.ops.append(f"{_colour(fill, 'rg')} {path} f")
        if stroke is not None:
            self.ops.append(f"{_colour(stroke, 'RG')} {width:.2f} w {path} S")

    def clip_left(self, x: float) -> None:
        """Limit drawing to the left of ``x`` until :meth:`restore`."""
        self.ops.append(f"q 0 0 {x:.2f} {PAGE_H} re W n")

    def restore(self) -> None:
        self.ops.append("Q")

    def line(self, x1: float, y1: float, x2: float, y2: float, color: tuple = BORDER, width: float = 0.8) -> None:
        self.ops.append(
            f"{_colour(color, 'RG')} {width} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float = 10,
        bold: bool = False,
        color: tuple = INK,
        align: str = "left",
    ) -> None:
        value = str(value)
        if align == "right":
            x -= text_width(value, size, bold)
        elif align == "center":
            x -= text_width(value, size, bold) / 2
        font = "F2" if bold else "F1"
        self.ops.append(
            f"BT /{font} {size} Tf {_colour(color, 'rg')} {x:.2f} {y:.2f} Td ({_escape(value)}) Tj ET"
        )

    def stream(self) -> bytes:
        return "\n".join(self.ops).encode("latin-1")


def _logo(p: _Page, x: float, y: float, size: float) -> None:
    """The 42Voice mark: a rounded square outline holding three level bars.

    Coordinates are those of the 1312px square around the mark in the logo
    artwork (origin top-left), scaled to ``size`` points.
    """
    s = size / 1312

    def box(left: float, top: float, w: float, h: float, r: float, **kw: Any) -> None:
        p.round_rect(x + left * s, y + size - (top + h) * s, w * s, h * s, r * s, **kw)

    # Outline: the stroke is centred on this path.
    box(169, 169, 974, 974, 244, stroke=TEAL, width=98 * s)
    box(382, 718, 122, 304, 61, fill=TEAL)
    # Middle bar: blue underneath, left half teal.
    box(595, 535, 122, 487, 61, fill=BLUE)
    p.clip_left(x + 656 * s)
    box(595, 535, 122, 487, 61, fill=TEAL)
    p.restore()
    box(808, 657, 122, 365, 61, fill=BLUE)


def _assemble(content: bytes, title: str) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            "/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>"
        ).encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        f"<< /Title ({_escape(title)}) /Author (42Voice) >>".encode("latin-1"),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {len(objects)} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y")
    return str(value) if value else "-"


def _money(cents: int, currency: str = "usd") -> str:
    symbol = "$" if currency.lower() == "usd" else currency.upper() + " "
    return f"{symbol}{cents / 100:,.2f}"


def _lines(value: str | None, separator: str) -> list[str]:
    return [part.strip() for part in (value or "").split(separator) if part.strip()]


def build_invoice_pdf(d: dict[str, Any], seller: dict[str, str] | None = None) -> bytes:
    """Render a paid purchase.

    ``d``: invoice_number, paid_at, expires_at, customer_name, customer_email,
    customer_address (newline separated), plan_name, minutes, validity_days,
    amount_cents, currency, payment_method, reference.
    ``seller``: name, address ("|" separated), email, website, tax_id.
    """
    seller = seller or {}
    seller_name = seller.get("name") or "42Voice"
    website = seller.get("website") or ""
    email = seller.get("email") or ""

    currency = (d.get("currency") or "usd").lower()
    code = currency.upper()
    amount = _money(d["amount_cents"], currency)
    minutes = int(d.get("minutes") or 0)
    validity = int(d.get("validity_days") or 30)
    number = d.get("invoice_number") or "-"
    paid_on = _date(d.get("paid_at"))
    expires_on = _date(d.get("expires_at"))
    per_minute = (d["amount_cents"] / 100 / minutes) if minutes else 0

    p = _Page()

    # ------------------------------------------------------------- brand header
    p.rect(0, PAGE_H - 128, PAGE_W, 128, NAVY)
    p.rect(0, PAGE_H - 132, PAGE_W / 2, 4, TEAL)
    p.rect(PAGE_W / 2, PAGE_H - 132, PAGE_W / 2, 4, BLUE)

    _logo(p, MARGIN - 8, PAGE_H - 100, 72)
    wx, wy = MARGIN + 72, PAGE_H - 66
    p.text(wx, wy, "42", 27, True, TEAL)
    p.text(wx + text_width("42", 27, True), wy, "Voice", 27, True, BLUE)
    p.text(wx, wy - 17, "Voice AI platform", 9.5, False, ON_NAVY)

    p.text(RIGHT, PAGE_H - 52, "INVOICE", 26, True, WHITE, "right")
    p.text(RIGHT, PAGE_H - 70, number, 10.5, False, ON_NAVY, "right")
    p.round_rect(RIGHT - 58, PAGE_H - 104, 58, 20, 10, fill=TEAL)
    p.text(RIGHT - 29, PAGE_H - 98, "PAID", 10.5, True, NAVY, "center")

    # --------------------------------------------------------- headline + facts
    y = PAGE_H - 170
    p.text(MARGIN, y, f"{amount} {code} paid on {paid_on}", 17, True, INK)
    p.text(MARGIN, y - 16, "Thank you for your payment. Your call minutes are ready to use.", 9.5, False, MUTED)

    y -= 62
    p.round_rect(MARGIN, y - 18, PAGE_W - 2 * MARGIN, 46, 8, fill=PANEL)
    facts = [
        ("INVOICE NUMBER", number),
        ("DATE OF ISSUE", paid_on),
        ("DATE PAID", paid_on),
        ("PAYMENT METHOD", d.get("payment_method") or "Card (Stripe)"),
    ]
    column = (PAGE_W - 2 * MARGIN - 24) / 4
    for i, (label, value) in enumerate(facts):
        x = MARGIN + 12 + i * column
        p.text(x, y + 13, label, 7.5, True, MUTED)
        p.text(x, y - 5, fit(value, 10, column - 10, True), 10, True)

    # ------------------------------------------------------------ from / bill to
    y -= 50
    half = (PAGE_W - 2 * MARGIN) / 2
    seller_lines = _lines(seller.get("address"), "|")
    if seller.get("tax_id"):
        seller_lines.append(f"{seller.get('tax_id_label') or 'Tax ID'}: {seller['tax_id']}")
    seller_lines += [v for v in (email, website) if v]

    buyer_name = d.get("customer_name") or d.get("customer_email") or "Customer"
    buyer_lines = _lines(d.get("customer_address"), "\n")
    if d.get("customer_email") and d.get("customer_email") != buyer_name:
        buyer_lines.append(d["customer_email"])

    def party(x: float, heading: str, name: str, lines: list[str]) -> float:
        p.text(x, y, heading, 8, True, TEAL_DARK)
        p.line(x, y - 6, x + 28, y - 6, TEAL, 2)
        p.text(x, y - 24, fit(name, 11.5, half - 20, True), 11.5, True)
        ly = y - 40
        for line in lines[:6]:
            p.text(x, ly, fit(line, 9.5, half - 20), 9.5, False, MUTED)
            ly -= 13.5
        return ly

    bottom = min(
        party(MARGIN, "FROM", seller_name, seller_lines),
        party(MARGIN + half, "BILL TO", buyer_name, buyer_lines),
    )

    # -------------------------------------------------------------- line items
    y = bottom - 22
    col_minutes, col_rate, col_amount = RIGHT - 190, RIGHT - 100, RIGHT - 12
    p.round_rect(MARGIN, y - 8, PAGE_W - 2 * MARGIN, 26, 6, fill=NAVY)
    p.text(MARGIN + 12, y + 1, "DESCRIPTION", 8, True, WHITE)
    p.text(col_minutes, y + 1, "MINUTES", 8, True, WHITE, "right")
    p.text(col_rate, y + 1, "RATE / MIN", 8, True, WHITE, "right")
    p.text(col_amount, y + 1, "AMOUNT", 8, True, WHITE, "right")

    y -= 32
    title = f"{d.get('plan_name') or 'Plan'} plan - voice call minutes"
    p.text(MARGIN + 12, y, fit(title, 11, 240, True), 11, True)
    p.text(MARGIN + 12, y - 15, f"Service period: {paid_on} to {expires_on}", 8.8, False, MUTED)
    p.text(col_minutes, y, f"{minutes:,}", 10.5, False, INK, "right")
    p.text(col_rate, y, f"${per_minute:,.4f}", 10.5, False, INK, "right")
    p.text(col_amount, y, amount, 10.5, True, INK, "right")
    p.line(MARGIN, y - 28, RIGHT, y - 28)

    # ------------------------------------------------------------------ totals
    y -= 50
    label_x = RIGHT - 210
    for label, value, bold in (
        ("Subtotal", amount, False),
        ("Total", amount, True),
        ("Amount paid", amount, False),
    ):
        p.text(label_x, y, label, 10, bold, INK if bold else MUTED)
        p.text(col_amount, y, value, 10, bold, INK, "right")
        y -= 18
    y -= 6
    p.round_rect(label_x - 12, y - 14, RIGHT - label_x + 12, 28, 6, fill=TINT, stroke=TEAL, width=0.8)
    p.text(label_x, y - 4, "Amount due", 11, True, TEAL_DARK)
    p.text(col_amount, y - 4, f"{_money(0, currency)} {code}", 12, True, TEAL_DARK, "right")

    # ------------------------------------------------------- payment and terms
    y -= 54
    box_h = 106
    gap = 12
    box_w = (PAGE_W - 2 * MARGIN - gap) / 2
    p.round_rect(MARGIN, y - box_h, box_w, box_h, 8, stroke=BORDER)
    p.text(MARGIN + 12, y - 18, "PAYMENT DETAILS", 8, True, TEAL_DARK)
    details = [
        ("Method", d.get("payment_method") or "Card (Stripe)"),
        ("Processor", "Stripe"),
        ("Status", "Paid"),
        ("Reference", d.get("reference") or "-"),
    ]
    dy = y - 36
    for label, value in details:
        p.text(MARGIN + 12, dy, label, 9, False, MUTED)
        p.text(MARGIN + 74, dy, fit(value, 9, box_w - 86), 9, False, INK)
        dy -= 17

    tx = MARGIN + box_w + gap
    p.round_rect(tx, y - box_h, box_w, box_h, 8, stroke=BORDER)
    p.text(tx + 12, y - 18, "PLAN TERMS", 8, True, TEAL_DARK)
    terms = [
        f"Minutes added: {minutes:,}",
        f"Valid for {validity} days, until {expires_on}.",
        "Minutes are used as calls are completed,",
        "based on the length of each call.",
        "Unused minutes expire with the plan.",
    ]
    ty = y - 36
    for line in terms:
        p.text(tx + 12, ty, line, 9, False, INK if line == terms[0] else MUTED)
        ty -= 14

    # ------------------------------------------------------------------ footer
    p.line(MARGIN, 78, RIGHT, 78)
    contact = " or ".join(v for v in (email, website) if v) or "your account team"
    p.text(MARGIN, 60, f"Questions about this invoice? Contact {contact}.", 9.5, True)
    p.text(MARGIN, 45, "This is a computer-generated invoice and does not need a signature.", 8.5, False, MUTED)
    p.text(RIGHT, 45, "Page 1 of 1", 8.5, False, MUTED, "right")
    p.rect(0, 0, PAGE_W / 2, 8, TEAL)
    p.rect(PAGE_W / 2, 0, PAGE_W / 2, 8, BLUE)

    return _assemble(p.stream(), f"Invoice {number}")
