from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch, mm
from reportlab.platypus import (
    CondPageBreak,
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.config import get_settings

# ---------------------------------------------------------------------------
# Page geometry
# ---------------------------------------------------------------------------
PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN_LEFT = 36
MARGIN_RIGHT = 36
MARGIN_TOP = 72
MARGIN_BOTTOM = 48
CONTENT_WIDTH = PAGE_WIDTH - MARGIN_LEFT - MARGIN_RIGHT   # ~523 pt  /  7.26 inch

# ---------------------------------------------------------------------------
# Colour palette  (refreshed, higher contrast)
# ---------------------------------------------------------------------------
NAVY      = colors.HexColor("#0D2E3B")   # header bar, section headings
TEAL      = colors.HexColor("#0B6E6E")   # accent / table headers
TEAL_LT   = colors.HexColor("#E0F2F1")   # teal-tinted backgrounds
SKY       = colors.HexColor("#E8F4FD")   # alt row tint / callout bg
AMBER     = colors.HexColor("#D97706")   # warning / note accent
AMBER_LT  = colors.HexColor("#FEF3C7")   # amber callout bg
GREEN     = colors.HexColor("#15803D")   # positive badge
GREEN_LT  = colors.HexColor("#DCFCE7")   # green callout bg
SLATE     = colors.HexColor("#334155")   # body text
MUTED     = colors.HexColor("#64748B")   # labels / secondary text
BORDER    = colors.HexColor("#CBD5E1")   # table borders
PALE      = colors.HexColor("#F8FAFC")   # alternate row fill
WHITE     = colors.white


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _safe(value: Any) -> str:
    """Coerce any value to a clean ASCII-safe string for ReportLab."""
    if value is None:
        return ""
    if isinstance(value, list):
        return "  |  ".join(_safe(v) for v in value if v not in (None, ""))
    if isinstance(value, dict):
        return "  ".join(f"{k}: {_safe(v)}" for k, v in value.items())
    text = str(value)
    replacements = {
        "\u20b9": "INR ", "\u2018": "'", "\u2019": "'",
        "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
        "\u2026": "...", "\u00a0": " ", "\u2764": "love",
        "\u00b0": " deg", "\u00b2": "2",
    }
    for src, tgt in replacements.items():
        text = text.replace(src, tgt)
    return text.encode("ascii", "ignore").decode("ascii").strip()


def _esc(value: Any) -> str:
    return escape(_safe(value))


def _money(value: Any, currency: str = "INR") -> str:
    if value in (None, ""):
        return "-"
    try:
        return f"{currency} {float(value):,.0f}"
    except (TypeError, ValueError):
        return f"{currency} {value}"


def _temp(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.0f} C"
    except (TypeError, ValueError):
        return str(value)


def _truncate(text: str, max_chars: int) -> str:
    text = _safe(text)
    return text if len(text) <= max_chars else text[:max_chars - 1] + "..."


# ---------------------------------------------------------------------------
# Style factory
# ---------------------------------------------------------------------------

def _build_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()

    def ps(name: str, **kw) -> ParagraphStyle:
        parent_name = kw.pop("parent", "BodyText")
        parent = base.get(parent_name, base["BodyText"])
        return ParagraphStyle(name, parent=parent, **kw)

    return {
        # ── section / display ──────────────────────────────────────────
        "cover_title": ps("CoverTitle", parent="Title",
                          fontName="Helvetica-Bold", fontSize=28, leading=34,
                          textColor=WHITE, alignment=TA_LEFT, spaceAfter=4),
        "cover_sub":   ps("CoverSub",
                          fontSize=11, leading=15, textColor=colors.HexColor("#B2D8D8"),
                          alignment=TA_LEFT),
        "section":     ps("Section", parent="Heading2",
                          fontName="Helvetica-Bold", fontSize=13, leading=17,
                          textColor=NAVY, spaceBefore=14, spaceAfter=6),
        "subsection":  ps("SubSection",
                          fontName="Helvetica-Bold", fontSize=10, leading=13,
                          textColor=TEAL, spaceBefore=8, spaceAfter=4),
        # ── body ──────────────────────────────────────────────────────
        "body":        ps("Body", fontSize=9, leading=13, textColor=SLATE),
        "body_sm":     ps("BodySm", fontSize=8.2, leading=11.5, textColor=MUTED),
        "note":        ps("Note", fontSize=8.4, leading=12, textColor=SLATE),
        # ── table cells ───────────────────────────────────────────────
        "cell":        ps("Cell", fontSize=8.5, leading=12, textColor=SLATE),
        "cell_bold":   ps("CellBold", fontName="Helvetica-Bold",
                          fontSize=8.5, leading=12, textColor=NAVY),
        "cell_hdr":    ps("CellHdr", fontName="Helvetica-Bold",
                          fontSize=8, leading=11, textColor=WHITE),
        "cell_muted":  ps("CellMuted", fontSize=8, leading=11, textColor=MUTED),
        # ── metric tiles ──────────────────────────────────────────────
        "tile_label":  ps("TileLabel", fontName="Helvetica-Bold",
                          fontSize=7, leading=9, textColor=MUTED,
                          alignment=TA_CENTER),
        "tile_value":  ps("TileValue", fontName="Helvetica-Bold",
                          fontSize=11, leading=14, textColor=NAVY,
                          alignment=TA_CENTER),
        # ── misc ──────────────────────────────────────────────────────
        "tag":         ps("Tag", fontName="Helvetica-Bold",
                          fontSize=7.5, leading=10, textColor=WHITE,
                          alignment=TA_CENTER),
        "small":       ps("Small", fontSize=7.5, leading=10, textColor=MUTED),
    }


# ---------------------------------------------------------------------------
# Low-level table builders
# ---------------------------------------------------------------------------

class _Tables:
    """Stateless factory methods for the various table shapes used in the PDF."""

    @staticmethod
    def styled(
        rows: list[list[Any]],
        col_widths: list[float],
        styles: dict[str, ParagraphStyle],
        *,
        has_header: bool = True,
        header_color: colors.Color = TEAL,
        repeat_header: bool = True,
    ) -> Table:
        """Generic zebra-striped table with an optional teal header row."""
        rendered: list[list[Paragraph]] = []
        for r_idx, row in enumerate(rows):
            is_header = has_header and r_idx == 0
            rendered.append([
                cell if isinstance(cell, Paragraph)
                else Paragraph(_esc(cell), styles["cell_hdr" if is_header else "cell"])
                for cell in row
            ])

        t = Table(rendered, colWidths=col_widths,
                  repeatRows=1 if (has_header and repeat_header) else 0)
        cmds = [
            ("BOX",        (0, 0), (-1, -1), 0.4, BORDER),
            ("INNERGRID",  (0, 0), (-1, -1), 0.25, BORDER),
            ("VALIGN",     (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING",  (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING",   (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 6),
            ("ROWBACKGROUNDS", (0, 1 if has_header else 0), (-1, -1),
             [WHITE, PALE]),
        ]
        if has_header:
            cmds += [
                ("BACKGROUND", (0, 0), (-1, 0), header_color),
                ("TEXTCOLOR",  (0, 0), (-1, 0), WHITE),
            ]
        t.setStyle(TableStyle(cmds))
        return t

    @staticmethod
    def kv(
        pairs: list[tuple[str, str]],
        styles: dict[str, ParagraphStyle],
        col_widths: tuple[float, float] = (1.5 * inch, 5.6 * inch),
    ) -> Table:
        """Two-column key → value table (no header row)."""
        rows = [
            [Paragraph(_esc(k), styles["cell_bold"]),
             Paragraph(_esc(v), styles["cell"])]
            for k, v in pairs if v
        ]
        if not rows:
            return Table([[Paragraph("", styles["cell"])]], colWidths=[sum(col_widths)])
        t = Table(rows, colWidths=list(col_widths))
        t.setStyle(TableStyle([
            ("BOX",          (0, 0), (-1, -1), 0.4, BORDER),
            ("INNERGRID",    (0, 0), (-1, -1), 0.25, BORDER),
            ("VALIGN",       (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING",  (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING",   (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 5),
            ("BACKGROUND",   (0, 0), (0, -1), PALE),
            ("ROWBACKGROUNDS",(0, 0), (-1, -1), [WHITE, PALE]),
        ]))
        return t

    @staticmethod
    def callout(
        title: str,
        body: Any,
        styles: dict[str, ParagraphStyle],
        *,
        color: colors.Color = TEAL,
        bg: colors.Color | None = None,
    ) -> Table:
        """Highlighted callout box (AI summary, planner review, notes)."""
        if bg is None:
            bg = AMBER_LT if color == AMBER else (GREEN_LT if color == GREEN else TEAL_LT)
        if isinstance(body, list):
            body_text = "<br/>".join(f"• {_esc(item)}" for item in body if item)
        elif isinstance(body, dict):
            body_text = "<br/>".join(
                f"<b>{_esc(k).replace('_', ' ').title()}:</b> {_esc(v)}"
                for k, v in body.items()
            )
        else:
            body_text = _esc(body)

        content = f"<b>{_esc(title)}</b><br/><font color='#{SLATE.hexval()[2:]}' size='8.5'>{body_text}</font>"
        t = Table([[Paragraph(content, styles["note"])]], colWidths=[CONTENT_WIDTH])
        t.setStyle(TableStyle([
            ("BACKGROUND",   (0, 0), (-1, -1), bg),
            ("LEFTBORDER",   (0, 0), (0, -1), 3, color),   # accent left stripe
            ("BOX",          (0, 0), (-1, -1), 0.4, color),
            ("LEFTPADDING",  (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING",   (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 8),
        ]))
        return t

    @staticmethod
    def tiles(
        metrics: list[tuple[str, str]],
        styles: dict[str, ParagraphStyle],
        cols: int = 3,
    ) -> Table:
        """Metric tile grid (label on top, value below)."""
        tile_w = CONTENT_WIDTH / cols
        # Fill to complete rows
        while len(metrics) % cols:
            metrics.append(("", ""))

        def _tile(label: str, value: str) -> Table:
            inner = Table(
                [[Paragraph(_esc(label).upper(), styles["tile_label"])],
                 [Paragraph(_esc(value), styles["tile_value"])]],
                colWidths=[tile_w - 2],
            )
            inner.setStyle(TableStyle([
                ("BACKGROUND",   (0, 0), (-1, -1), PALE),
                ("BOX",          (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING",   (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING",(0, 0), (-1, -1), 8),
                ("LEFTPADDING",  (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("ALIGN",        (0, 0), (-1, -1), "CENTER"),
                ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
            ]))
            return inner

        rows = []
        for i in range(0, len(metrics), cols):
            chunk = metrics[i:i + cols]
            rows.append([_tile(lbl, val) for lbl, val in chunk])

        outer = Table(rows, colWidths=[tile_w] * cols)
        outer.setStyle(TableStyle([
            ("LEFTPADDING",  (0, 0), (-1, -1), 1),
            ("RIGHTPADDING", (0, 0), (-1, -1), 1),
            ("TOPPADDING",   (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 2),
        ]))
        return outer

    @staticmethod
    def options(
        items: list[dict[str, Any]],
        styles: dict[str, ParagraphStyle],
        *,
        name_key: str = "name",
        desc_key: str = "description",
        meta_keys: list[str] | None = None,
        max_items: int = 5,
        max_desc_chars: int = 280,
    ) -> Table | None:
        """
        Compact two-column option table.
        Left col: bold name + optional small meta tags.
        Right col: truncated description + optional URL.
        """
        valid = [it for it in items if isinstance(it, dict)][:max_items]
        if not valid:
            return None

        name_w = 1.8 * inch
        desc_w = CONTENT_WIDTH - name_w

        rows: list[list[Paragraph]] = [
            [Paragraph("Option", styles["cell_hdr"]),
             Paragraph("Details", styles["cell_hdr"])]
        ]

        for item in valid:
            name = _truncate(item.get(name_key) or item.get("title") or "Option", 60)
            desc_raw = item.get(desc_key) or item.get("content") or ""
            if not desc_raw:
                type_text = _safe(item.get("type", "")).replace("_", " ")
                dist = item.get("distance_from_center_km")
                if type_text and dist is not None:
                    desc_raw = f"{type_text.title()} located about {dist} km from the city center."
                elif type_text:
                    desc_raw = f"{type_text.title()} recommended from live location data."
                else:
                    desc_raw = "Recommended from live location data."
            desc = _truncate(desc_raw, max_desc_chars)

            # Build meta tag line (e.g. estimated_nightly, url)
            meta_parts: list[str] = []
            if meta_keys:
                for k in meta_keys:
                    v = item.get(k)
                    if v and k not in (name_key, desc_key):
                        label = k.replace("_", " ").title()
                        meta_parts.append(f"<b>{_esc(label)}:</b> {_esc(v)}")
            url = item.get("url") or ""
            if url:
                meta_parts.append(f"<font color='#0B6E6E'>{_esc(url[:60])}</font>")

            meta_line = "  ·  ".join(meta_parts)

            name_cell = Paragraph(
                f"<b>{_esc(name)}</b>"
                + (f"<br/><font size='7.5' color='#64748B'>{meta_line}</font>" if meta_line else ""),
                styles["cell"],
            )
            desc_cell = Paragraph(_esc(desc), styles["cell"])
            rows.append([name_cell, desc_cell])

        t = Table(rows, colWidths=[name_w, desc_w], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, 0), TEAL),
            ("TEXTCOLOR",     (0, 0), (-1, 0), WHITE),
            ("BOX",           (0, 0), (-1, -1), 0.4, BORDER),
            ("INNERGRID",     (0, 0), (-1, -1), 0.25, BORDER),
            ("VALIGN",        (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING",   (0, 0), (-1, -1), 8),
            ("RIGHTPADDING",  (0, 0), (-1, -1), 8),
            ("TOPPADDING",    (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("ROWBACKGROUNDS",(0, 1), (-1, -1), [WHITE, PALE]),
            ("LINEABOVE",     (0, 1), (-1, -1), 0.25, BORDER),
        ]))
        return t


# ---------------------------------------------------------------------------
# Chrome (header / footer drawn directly on canvas every page)
# ---------------------------------------------------------------------------

def _draw_chrome(
    canvas: Any,
    doc: Any,
    trip_id: str,
    report: dict[str, Any],
) -> None:
    canvas.saveState()

    # ── top bar ──────────────────────────────────────────────────────────
    canvas.setFillColor(NAVY)
    canvas.rect(0, PAGE_HEIGHT - MARGIN_TOP + 4, PAGE_WIDTH, MARGIN_TOP, stroke=0, fill=1)

    canvas.setFillColor(WHITE)
    canvas.setFont("Helvetica-Bold", 12)
    canvas.drawString(MARGIN_LEFT, PAGE_HEIGHT - 28, "Voyage Atlas")

    canvas.setFillColor(colors.HexColor("#7DD3CC"))
    canvas.setFont("Helvetica", 8)
    canvas.drawString(MARGIN_LEFT, PAGE_HEIGHT - 42, "AI-Powered Trip Planner")

    canvas.setFillColor(WHITE)
    canvas.setFont("Helvetica", 8)
    title = _safe(report.get("title", "Trip Plan"))
    canvas.drawRightString(PAGE_WIDTH - MARGIN_RIGHT, PAGE_HEIGHT - 28, title[:60])
    canvas.drawRightString(PAGE_WIDTH - MARGIN_RIGHT, PAGE_HEIGHT - 42, f"ID {trip_id}")

    # ── bottom bar ───────────────────────────────────────────────────────
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN_LEFT, MARGIN_BOTTOM - 4, PAGE_WIDTH - MARGIN_RIGHT, MARGIN_BOTTOM - 4)

    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(MARGIN_LEFT, MARGIN_BOTTOM - 18, "Generated by Multi-Agent AI Trip Planner")
    canvas.drawRightString(PAGE_WIDTH - MARGIN_RIGHT, MARGIN_BOTTOM - 18,
                           f"Page {doc.page}")
    canvas.restoreState()


# ---------------------------------------------------------------------------
# Section divider
# ---------------------------------------------------------------------------

def _section_rule(styles: dict[str, ParagraphStyle], title: str) -> list[Any]:
    return [
        Spacer(1, 6),
        HRFlowable(width=CONTENT_WIDTH, thickness=0.5, color=BORDER, spaceAfter=0),
        Paragraph(title, styles["section"]),
    ]


# ---------------------------------------------------------------------------
# Main service
# ---------------------------------------------------------------------------

class PdfService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.reports_dir = Path(self.settings.reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self._tb = _Tables()

    def build_report(self, trip_id: str, report: dict[str, Any]) -> str:
        path = self.reports_dir / f"{trip_id}.pdf"
        styles = _build_styles()
        story: list[Any] = []

        self._cover(story, styles, trip_id, report)
        self._snapshot(story, styles, report)
        self._city_briefing(story, styles, report.get("places", {}))
        self._weather(story, styles, report.get("weather", {}))
        self._transport(story, styles, report.get("transport", {}))
        self._hotels(story, styles, report.get("hotels", {}))
        self._cuisine(story, styles, report.get("cuisine", {}))
        self._safety(story, styles, report.get("safety", {}))
        self._emergency(story, styles, report.get("emergency", {}))
        self._budget(story, styles, report.get("budget", {}))
        self._itinerary(story, styles, report.get("itinerary", {}))

        doc = SimpleDocTemplate(
            str(path),
            pagesize=A4,
            rightMargin=MARGIN_RIGHT,
            leftMargin=MARGIN_LEFT,
            topMargin=MARGIN_TOP,
            bottomMargin=MARGIN_BOTTOM,
            title=_safe(report.get("title", "Trip Plan")),
            author="Multi-Agent Trip Planner",
        )
        cb = lambda c, d: _draw_chrome(c, d, trip_id, report)
        doc.build(story, onFirstPage=cb, onLaterPages=cb)
        return str(path)

    # ------------------------------------------------------------------ cover
    def _cover(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        trip_id: str,
        report: dict[str, Any],
    ) -> None:
        overview = report.get("overview", {})
        title    = _safe(report.get("title", "Personalized Trip Plan"))
        route    = _safe(overview.get("route", title))
        summary  = _safe(overview.get("summary", ""))

        # Dark hero banner
        hero = Table(
            [[
                Paragraph(f"<font color='white'><b>{_esc(title)}</b></font>", styles["cover_title"]),
            ]],
            colWidths=[CONTENT_WIDTH],
        )
        hero.setStyle(TableStyle([
            ("BACKGROUND",   (0, 0), (-1, -1), NAVY),
            ("LEFTPADDING",  (0, 0), (-1, -1), 18),
            ("RIGHTPADDING", (0, 0), (-1, -1), 18),
            ("TOPPADDING",   (0, 0), (-1, -1), 22),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 22),
        ]))
        story.append(hero)
        story.append(Spacer(1, 8))

        # Route + summary row
        meta = Table(
            [[
                Paragraph(
                    f"<font color='#{TEAL.hexval()[2:]}'><b>Route:</b></font>  {_esc(route)}",
                    styles["body"],
                ),
                Paragraph(
                    f"<font color='#{MUTED.hexval()[2:]}'>Trip ID: {escape(trip_id)}</font>",
                    ParagraphStyle("rt", parent=styles["body"], alignment=TA_RIGHT),
                ),
            ]],
            colWidths=[CONTENT_WIDTH * 0.72, CONTENT_WIDTH * 0.28],
        )
        meta.setStyle(TableStyle([
            ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING",  (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING",   (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING",(0, 0), (-1, -1), 0),
        ]))
        story.append(meta)

        if summary:
            story.append(Spacer(1, 6))
            story.append(Paragraph(_esc(summary), styles["body"]))

        story.append(Spacer(1, 14))

    # --------------------------------------------------------------- snapshot
    def _snapshot(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        report: dict[str, Any],
    ) -> None:
        story.append(CondPageBreak(2 * inch))
        story += _section_rule(styles, "Trip Snapshot")

        overview = report.get("overview", {})
        budget   = report.get("budget", {})
        currency = budget.get("currency", "INR")

        metrics: list[tuple[str, str]] = [
            ("Route",     _safe(overview.get("route", ""))),
            ("Dates",     self._extract_dates(_safe(overview.get("summary", "")))),
            ("Travellers",self._extract_travellers(_safe(overview.get("summary", "")))),
            ("Total Budget", _money(budget.get("total"), currency)),
            ("Per Person",   _money(budget.get("per_person"), currency)),
            ("Status", "Approved" if budget.get("approved", True) else "Review needed"),
        ]
        story.append(self._tb.tiles(metrics, styles, cols=3))

        notes = overview.get("review_notes", [])
        if notes:
            story.append(Spacer(1, 8))
            story.append(self._tb.callout(
                "Planner Notes", notes, styles,
                color=GREEN if budget.get("approved", True) else AMBER,
            ))
        story.append(Spacer(1, 10))

    # --------------------------------------------------------- city briefing
    def _city_briefing(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        places: dict[str, Any],
    ) -> None:
        """City briefing is driven entirely by the places data from the AI pipeline."""
        if not places:
            return
        story.append(CondPageBreak(2.5 * inch))
        dest = _safe(places.get("destination", "Destination"))
        story += _section_rule(styles, f"Top Places And Experiences — {dest}")

        # AI summary callout
        summary = _safe(places.get("summary", ""))
        if summary:
            story.append(self._tb.callout("AI Destination Briefing", summary, styles, color=TEAL))
            story.append(Spacer(1, 8))

        # Attractions — compact cards
        attractions = places.get("attractions", [])
        if attractions:
            story.append(Paragraph("Curated Attractions", styles["subsection"]))
            tbl = self._tb.options(
                attractions, styles,
                desc_key="description",
                max_items=6,
                max_desc_chars=220,
            )
            if tbl:
                story.append(tbl)
            story.append(Spacer(1, 8))

        # Best areas — simple kv
        areas = places.get("areas", [])
        if areas:
            story.append(Paragraph("Best Areas To Base Yourself", styles["subsection"]))
            pairs = []
            for a in areas[:4]:
                if isinstance(a, dict):
                    name = _safe(a.get("name", "Area"))
                    desc = _truncate(a.get("description") or a.get("details") or "", 160)
                    pairs.append((name, desc))
            if pairs:
                story.append(self._tb.kv(pairs, styles, col_widths=(1.7 * inch, 5.4 * inch)))
            story.append(Spacer(1, 8))

        # Planning tips
        tips = places.get("tips", [])
        if tips:
            story.append(Paragraph("Planning Tips", styles["subsection"]))
            tip_text = "<br/>".join(f"• {_esc(t)}" for t in tips[:4] if t)
            story.append(Paragraph(tip_text, styles["body"]))
        story.append(Spacer(1, 6))

    # --------------------------------------------------------------- weather
    def _weather(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        weather: dict[str, Any],
    ) -> None:
        if not weather:
            return
        story.append(CondPageBreak(2.2 * inch))
        dest = _safe(weather.get("destination", "Weather"))
        story += _section_rule(styles, f"Weather — {dest}")

        # AI summary (primary content)
        ai_sum = _safe(weather.get("ai_summary", ""))
        note   = _safe(weather.get("note", ""))
        if ai_sum:
            story.append(self._tb.callout("Forecast Summary", ai_sum, styles, color=TEAL))
            story.append(Spacer(1, 6))
        if note:
            story.append(self._tb.callout("Note", note, styles, color=AMBER))
            story.append(Spacer(1, 6))

        # Seasonal tips
        guidance = weather.get("seasonal_guidance", [])
        if guidance:
            tip_text = "<br/>".join(f"• {_esc(t)}" for t in guidance[:4] if t)
            story.append(Paragraph(tip_text, styles["body"]))
            story.append(Spacer(1, 6))

        # Compact forecast table — date / high / low / condition / rain
        forecast = weather.get("forecast", [])
        if forecast:
            rows: list[list[Any]] = [[
                Paragraph("Date",      styles["cell_hdr"]),
                Paragraph("High",      styles["cell_hdr"]),
                Paragraph("Low",       styles["cell_hdr"]),
                Paragraph("Condition", styles["cell_hdr"]),
                Paragraph("Rain mm",   styles["cell_hdr"]),
            ]]
            for item in forecast[:7]:
                date_raw  = _safe(item.get("date") or item.get("time") or "")
                # Show only MM-DD from ISO date
                date_disp = date_raw[5:] if len(date_raw) >= 7 else date_raw
                rows.append([
                    Paragraph(date_disp,              styles["cell"]),
                    Paragraph(_temp(item.get("max_temp_c") or item.get("temp_c")), styles["cell"]),
                    Paragraph(_temp(item.get("min_temp_c")),                        styles["cell"]),
                    Paragraph(_truncate(item.get("condition") or item.get("description") or item.get("summary") or "-", 30), styles["cell"]),
                    Paragraph(str(item.get("precip_mm") or "-"),                   styles["cell_muted"]),
                ])
            cw = [c * inch for c in [1.0, 0.85, 0.85, 3.0, 0.9]]
            story.append(
                self._tb.styled(rows, cw, styles, has_header=True)
            )
        story.append(Spacer(1, 10))

    # ------------------------------------------------------------- transport
    def _transport(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        transport: dict[str, Any],
    ) -> None:
        if not transport:
            return
        story.append(CondPageBreak(2.5 * inch))
        story += _section_rule(styles, "Getting There — Transport")

        # Road route summary
        route = transport.get("route", {})
        if route:
            pairs: list[tuple[str, str]] = []
            r_label = _safe(route.get("route") or
                           f"{route.get('source_city','')} to {route.get('destination_city','')}")
            if r_label:
                pairs.append(("Road Route", r_label))
            dist  = route.get("distance_km")
            dur   = route.get("duration_hours")
            if dist or dur:
                parts = []
                if dist: parts.append(f"{dist} km")
                if dur:  parts.append(f"{dur} h drive")
                pairs.append(("Distance", " | ".join(parts)))
            rec = _truncate(route.get("recommendation", ""), 180)
            if rec:
                pairs.append(("Tip", rec))
            if pairs:
                story.append(self._tb.kv(pairs, styles))
                story.append(Spacer(1, 8))

        # Flights
        flights = transport.get("flights", {})
        f_opts  = flights.get("options", [])
        if f_opts:
            story.append(Paragraph("Flights", styles["subsection"]))
            rows: list[list[Any]] = [[
                Paragraph("Flight", styles["cell_hdr"]),
                Paragraph("Timings", styles["cell_hdr"]),
                Paragraph("Price", styles["cell_hdr"]),
            ]]
            for item in f_opts[:4]:
                if not isinstance(item, dict):
                    continue
                rows.append([
                    Paragraph(_esc(item.get("name") or item.get("title") or "Flight"), styles["cell"]),
                    Paragraph(_esc(item.get("timings") or item.get("duration") or "check site"), styles["cell"]),
                    Paragraph(_esc(item.get("price") or item.get("price_estimate") or "check site"), styles["cell_bold"]),
                ])
            story.append(self._tb.styled(rows, [3.1 * inch, 2.0 * inch, 1.1 * inch], styles))
            story.append(Spacer(1, 8))

        # Trains
        trains = transport.get("trains", {})
        t_opts  = trains.get("options", [])
        if t_opts:
            story.append(Paragraph("Trains", styles["subsection"]))
            rows = [[
                Paragraph("Train", styles["cell_hdr"]),
                Paragraph("Timings", styles["cell_hdr"]),
                Paragraph("Price", styles["cell_hdr"]),
            ]]
            for item in t_opts[:3]:
                if not isinstance(item, dict):
                    continue
                rows.append([
                    Paragraph(_esc(item.get("name") or item.get("title") or "Train"), styles["cell"]),
                    Paragraph(_esc(item.get("timings") or item.get("duration") or "check site"), styles["cell"]),
                    Paragraph(_esc(item.get("price") or item.get("price_estimate") or "check site"), styles["cell_bold"]),
                ])
            story.append(self._tb.styled(rows, [2.8 * inch, 2.4 * inch, 1.1 * inch], styles))
            story.append(Spacer(1, 8))

        # Cabs
        cabs   = transport.get("cabs", {})
        c_opts = cabs.get("options", [])
        if c_opts:
            story.append(Paragraph("Cabs", styles["subsection"]))
            rows = [[
                Paragraph("Service", styles["cell_hdr"]),
                Paragraph("Timings", styles["cell_hdr"]),
                Paragraph("Price", styles["cell_hdr"]),
            ]]
            for item in c_opts[:3]:
                if not isinstance(item, dict):
                    continue
                rows.append([
                    Paragraph(_esc(item.get("name") or item.get("title") or "Cab service"), styles["cell"]),
                    Paragraph(_esc(item.get("timings") or item.get("duration") or "check site"), styles["cell"]),
                    Paragraph(_esc(item.get("price") or item.get("price_estimate") or "check site"), styles["cell_bold"]),
                ])
            story.append(self._tb.styled(rows, [2.8 * inch, 2.3 * inch, 1.1 * inch], styles))
            story.append(Spacer(1, 6))

    # --------------------------------------------------------------- hotels
    def _hotels(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        hotels: dict[str, Any],
    ) -> None:
        if not hotels:
            return
        story.append(CondPageBreak(2.2 * inch))
        dest = _safe(hotels.get("destination", "Hotels"))
        story += _section_rule(styles, f"Where to Stay — {dest}")

        if hotels.get("note"):
            story.append(self._tb.callout("Search Note", hotels["note"], styles, color=TEAL))
            story.append(Spacer(1, 6))

        recs = hotels.get("recommendations", [])
        if recs:
            tbl = self._tb.options(
                recs, styles,
                desc_key="why",
                meta_keys=["estimated_nightly", "estimated_nightly_inr", "distance_from_center_km", "type"],
                max_items=5,
                max_desc_chars=200,
            )
            if tbl:
                story.append(tbl)
        story.append(Spacer(1, 10))

    # --------------------------------------------------------------- cuisine
    def _cuisine(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        cuisine: dict[str, Any],
    ) -> None:
        if not cuisine:
            return
        suggestions = cuisine.get("suggestions", [])
        if not suggestions:
            return

        story.append(CondPageBreak(2 * inch))
        dest = _safe(cuisine.get("destination", ""))
        heading = f"Food Highlights{' — ' + dest if dest else ''}"
        story += _section_rule(styles, heading)

        pref = _safe(cuisine.get("preferences", ""))
        if pref:
            story.append(Paragraph(
                f"<b>Preference focus:</b> {_esc(pref)}", styles["body"]
            ))
            story.append(Spacer(1, 5))

        # Compact grid: name | area | what to try
        rows: list[list[Any]] = [[
            Paragraph("Name", styles["cell_hdr"]),
            Paragraph("Area", styles["cell_hdr"]),
            Paragraph("What To Try", styles["cell_hdr"]),
        ]]
        for item in suggestions[:6]:
            if not isinstance(item, dict):
                continue
            name = _truncate(item.get("name") or item.get("title") or "Local dish", 50)
            area = _truncate(item.get("area") or item.get("location") or dest, 45)
            desc = _truncate(item.get("what_to_try") or item.get("description") or item.get("try") or item.get("tip") or "", 120)
            rows.append([
                Paragraph(f"<b>{_esc(name)}</b>", styles["cell"]),
                Paragraph(_esc(area), styles["cell"]),
                Paragraph(_esc(desc), styles["cell"]),
            ])

        story.append(self._tb.styled(
            rows,
            [2.4 * inch, 1.3 * inch, CONTENT_WIDTH - 3.7 * inch],
            styles,
        ))
        story.append(Spacer(1, 10))

    # ---------------------------------------------------------------- safety
    def _safety(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        safety: dict[str, Any],
    ) -> None:
        tips = safety.get("tips", []) if safety else []
        if not tips:
            return
        story.append(CondPageBreak(1.8 * inch))
        story += _section_rule(styles, "Safety Tips")
        tip_text = "<br/>".join(f"• {_esc(t)}" for t in tips[:6] if t)
        story.append(
            self._tb.callout("Before You Travel", tip_text, styles, color=AMBER)
        )
        story.append(Spacer(1, 10))

    # ------------------------------------------------------------ emergency
    def _emergency(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        emergency: dict[str, Any],
    ) -> None:
        contacts = emergency.get("contacts", []) if emergency else []
        if not contacts:
            return
        story.append(CondPageBreak(2 * inch))
        dest = _safe(emergency.get("destination", ""))
        story += _section_rule(styles, f"Emergency Contacts{' — ' + dest if dest else ''}")

        rows: list[list[Any]] = [[
            Paragraph("Service",   styles["cell_hdr"]),
            Paragraph("Number",    styles["cell_hdr"]),
            Paragraph("Details",   styles["cell_hdr"]),
        ]]
        for c in contacts[:6]:
            if not isinstance(c, dict):
                continue
            rows.append([
                Paragraph(f"<b>{_esc(c.get('name',''))}</b>", styles["cell"]),
                Paragraph(_esc(c.get("number", "")),           styles["cell_bold"]),
                Paragraph(_truncate(c.get("details", "") or c.get("note", ""), 80), styles["cell"]),
            ])
        story.append(self._tb.styled(
            rows,
            [1.8 * inch, 1.1 * inch, CONTENT_WIDTH - 2.9 * inch],
            styles,
        ))
        story.append(Spacer(1, 10))

    # --------------------------------------------------------------- budget
    def _budget(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        budget: dict[str, Any],
    ) -> None:
        if not budget:
            return
        story.append(CondPageBreak(2.2 * inch))
        story += _section_rule(styles, "Budget Breakdown")

        currency = _safe(budget.get("currency", "INR"))
        approved = budget.get("approved", True)

        # Status badge callout
        status_text = "Budget is within the planned range." if approved \
            else "Budget needs optimisation — review high-cost categories."
        story.append(self._tb.callout(
            "Budget Status", status_text, styles,
            color=GREEN if approved else AMBER,
        ))
        story.append(Spacer(1, 8))

        # Category table
        categories = [
            ("Total Budget",  budget.get("total")),
            ("Per Person",    budget.get("per_person")),
            ("Accommodation", budget.get("hotel")),
            ("Transport",     budget.get("transport")),
            ("Food",          budget.get("food")),
            ("Activities",    budget.get("activities")),
            ("Contingency",   budget.get("buffer")),
        ]
        rows: list[list[Any]] = [[
            Paragraph("Category",   styles["cell_hdr"]),
            Paragraph("Estimate",   styles["cell_hdr"]),
            Paragraph("% of Total", styles["cell_hdr"]),
        ]]
        total = float(budget.get("total") or 1)
        for label, val in categories:
            if val is None:
                continue
            pct = f"{float(val) / total * 100:.0f}%" if label != "Total Budget" else "100%"
            rows.append([
                Paragraph(_esc(label), styles["cell_bold"] if label == "Total Budget" else styles["cell"]),
                Paragraph(_money(val, currency), styles["cell"]),
                Paragraph(pct, styles["cell_muted"]),
            ])
        story.append(self._tb.styled(
            rows,
            [2.8 * inch, 2.2 * inch, 2.1 * inch],
            styles,
        ))
        story.append(Spacer(1, 10))

    # ------------------------------------------------------------ itinerary
    def _itinerary(
        self,
        story: list[Any],
        styles: dict[str, ParagraphStyle],
        itinerary: dict[str, Any],
    ) -> None:
        days = itinerary.get("days", []) if itinerary else []
        if not days:
            return

        story.append(PageBreak())
        story += _section_rule(styles, "Day-by-Day Itinerary")
        story.append(Spacer(1, 4))

        for day in days:
            day_num  = _safe(day.get("day", ""))
            date_str = _safe(day.get("date", ""))
            title    = _safe(day.get("title", f"Day {day_num}"))

            # ── header row ──────────────────────────────────────────
            header_left  = f"<b>Day {_esc(day_num)}</b>  {_esc(date_str)}"
            header_right = f"<i>{_esc(title)}</i>"

            hdr = Table(
                [[
                    Paragraph(header_left,  styles["cell_hdr"]),
                    Paragraph(header_right, ParagraphStyle(
                        "DayHdrR", parent=styles["cell_hdr"], alignment=TA_RIGHT,
                    )),
                ]],
                colWidths=[CONTENT_WIDTH * 0.45, CONTENT_WIDTH * 0.55],
            )
            hdr.setStyle(TableStyle([
                ("BACKGROUND",   (0, 0), (-1, -1), NAVY),
                ("LEFTPADDING",  (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING",   (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING",(0, 0), (-1, -1), 7),
            ]))

            # ── body: three time slots ───────────────────────────────
            # Support {morning/afternoon/evening}, {plan}, and narrative formats
            plan_text = _safe(day.get("plan", ""))
            narrative = _safe(day.get("narrative", ""))
            
            if plan_text:
                slots = [("Full Day", plan_text)]
            elif narrative:
                # Narrative format: build from narrative, attractions, lunch, dinner
                slots = []
                if narrative:
                    slots.append(("Overview", narrative))
                
                # Add attractions as separate slots
                attractions = day.get("attractions", [])
                if attractions:
                    for i, attraction in enumerate(attractions[:3]):  # Limit to 3 attractions
                        # Handle both string and dictionary formats
                        if isinstance(attraction, dict):
                            attr_text = _safe(attraction.get("name", ""))
                        elif isinstance(attraction, str):
                            attr_text = _safe(attraction)
                        else:
                            attr_text = _safe(str(attraction))
                        
                        if attr_text:
                            slots.append((f"Attraction {i+1}", attr_text))
                
                # Add lunch and dinner
                lunch = _safe(day.get("lunch", ""))
                if lunch:
                    slots.append(("Lunch", lunch))
                    
                dinner = _safe(day.get("dinner", ""))
                if dinner:
                    slots.append(("Dinner", dinner))
            else:
                # Traditional morning/afternoon/evening format
                slots = []
                for slot_key, slot_label in [
                    ("morning",   "Morning"),
                    ("afternoon", "Afternoon"),
                    ("evening",   "Evening"),
                ]:
                    val = _safe(day.get(slot_key, ""))
                    if val:
                        slots.append((slot_label, val))

            # Each slot as a sub-row
            slot_rows = []
            for slot_label, slot_val in slots:
                slot_rows.append([
                    Paragraph(
                        f"<font color='#{TEAL.hexval()[2:]}'><b>{_esc(slot_label)}</b></font>",
                        styles["cell"],
                    ),
                    Paragraph(_esc(slot_val), styles["cell"]),
                ])

            if not slot_rows:
                slot_rows.append([Paragraph("", styles["cell"]), Paragraph("Details pending.", styles["cell"])])

            body_tbl = Table(
                slot_rows,
                colWidths=[0.9 * inch, CONTENT_WIDTH - 0.9 * inch],
            )
            body_tbl.setStyle(TableStyle([
                ("BACKGROUND",   (0, 0), (-1, -1), WHITE),
                ("BOX",          (0, 0), (-1, -1), 0.4, BORDER),
                ("LINEBELOW",    (0, 0), (-1, -2), 0.25, BORDER),
                ("LEFTPADDING",  (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING",   (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING",(0, 0), (-1, -1), 7),
                ("VALIGN",       (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND",   (0, 0), (0, -1), PALE),   # label col tint
            ]))

            story.append(KeepTogether([hdr, body_tbl, Spacer(1, 10)]))

    # ---------------------------------------------------------------- utils
    @staticmethod
    def _extract_dates(summary: str) -> str:
        import re
        # Match "DD Mon" or "YYYY-MM-DD" style dates
        m = re.search(r"(\d{1,2}\s+\w{3,9}\s+\d{4})\s+to\s+(\d{1,2}\s+\w{3,9}\s+\d{4})", summary, re.I)
        if m:
            return f"{m.group(1)} – {m.group(2)}"
        m2 = re.search(r"from\s+(.+?)\s+to\s+(.+?)[\.,]", summary, re.I)
        if m2:
            return f"{m2.group(1).strip()} – {m2.group(2).strip()}"
        return "See itinerary"

    @staticmethod
    def _extract_travellers(summary: str) -> str:
        import re
        m = re.search(r"(\d+)\s+travel", summary, re.I)
        return m.group(1) if m else "See details"


pdf_service = PdfService()
