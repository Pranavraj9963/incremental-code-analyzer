"""Reusable Streamlit UI components: theme CSS, pipeline bar, code highlighter, SVG graph."""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st

from analysis import ImpactReport

_STATUS_COLORS: dict[str, tuple[str, str, str]] = {
    # status -> (bg, border, text)
    "Completed": ("#DCFCE7", "#86EFAC", "#166534"),
    "Passed": ("#DCFCE7", "#86EFAC", "#166534"),
    "Applied": ("#DCFCE7", "#86EFAC", "#166534"),
    "VALIDATED": ("#DCFCE7", "#86EFAC", "#166534"),
    "Ready": ("#DBEAFE", "#93C5FD", "#1E40AF"),
    "Pending": ("#F1F5F9", "#CBD5E1", "#475569"),
    "Skipped": ("#F1F5F9", "#CBD5E1", "#475569"),
    "UNCHANGED": ("#F1F5F9", "#CBD5E1", "#475569"),
    "Indexed": ("#DBEAFE", "#93C5FD", "#1E40AF"),
    "NEW FILE": ("#DBEAFE", "#93C5FD", "#1E40AF"),
    "Re-indexed": ("#FEF3C7", "#FCD34D", "#92400E"),
    "CHANGED": ("#FEF3C7", "#FCD34D", "#92400E"),
    "Declined": ("#FEF3C7", "#FCD34D", "#92400E"),
    "Rolled Back": ("#FEF3C7", "#FCD34D", "#92400E"),
    "Failed": ("#FEE2E2", "#FCA5A5", "#991B1B"),
    "Rejected": ("#FEE2E2", "#FCA5A5", "#991B1B"),
    "REJECTED": ("#FEE2E2", "#FCA5A5", "#991B1B"),
    "DELETED FILE": ("#FEE2E2", "#FCA5A5", "#991B1B"),
    "Deleted": ("#FEE2E2", "#FCA5A5", "#991B1B"),
    "Error": ("#FEE2E2", "#FCA5A5", "#991B1B"),
}


def inject_light_css() -> None:
    """Apply clean, developer-focused light theme CSS without heavy animations."""
    st.markdown(
        """
        <style>
        .stApp {
            background-color: #F8FAFC;
        }
        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2rem;
        }
        div[data-testid="stMetric"] {
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 0.75rem 1rem;
        }
        .pipeline-wrap {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 0.4rem;
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 0.8rem 1rem;
            margin-bottom: 1rem;
        }
        .pipeline-stage {
            border-radius: 8px;
            padding: 0.4rem 0.7rem;
            font-size: 0.82rem;
            font-weight: 600;
            border: 1px solid #CBD5E1;
        }
        .pipeline-arrow {
            color: #64748B;
            font-weight: 700;
            font-size: 0.95rem;
        }
        .code-box {
            background: #FFFFFF;
            border: 1px solid #CBD5E1;
            border-radius: 8px;
            padding: 0.6rem 0;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.84rem;
            overflow-x: auto;
        }
        .code-line {
            display: flex;
            padding: 0.08rem 0.9rem;
            white-space: pre;
            color: #0F172A;
        }
        .code-line-hl {
            background-color: #FEE2E2;
            border-left: 4px solid #DC2626;
            font-weight: 600;
        }
        .code-ln {
            width: 3rem;
            color: #64748B;
            user-select: none;
            text-align: right;
            padding-right: 0.9rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def status_badge_html(label: str) -> str:
    """Return an inline HTML pill badge for status indicators."""
    bg, border, fg = _STATUS_COLORS.get(label, ("#F1F5F9", "#CBD5E1", "#334155"))
    safe_label = html.escape(label)
    return (
        f'<span style="display:inline-block;padding:0.15rem 0.55rem;border-radius:999px;'
        f'background:{bg};border:1px solid {border};color:{fg};font-size:0.78rem;font-weight:600;">'
        f"{safe_label}</span>"
    )


def render_workflow_pipeline(stage_statuses: list[tuple[str, str]]) -> None:
    """Render the 7-stage horizontal pipeline bar with live status indicators."""
    parts: list[str] = ['<div class="pipeline-wrap">']
    for idx, (stage_name, status) in enumerate(stage_statuses):
        bg, border, fg = _STATUS_COLORS.get(status, ("#F1F5F9", "#CBD5E1", "#475569"))
        parts.append(
            f'<div class="pipeline-stage" style="background:{bg};border-color:{border};color:{fg};">'
            f"{html.escape(stage_name)}<br/>"
            f'<span style="font-size:0.72rem;font-weight:500;">{html.escape(status)}</span>'
            f"</div>"
        )
        if idx < len(stage_statuses) - 1:
            parts.append('<span class="pipeline-arrow">&rarr;</span>')
    parts.append("</div>")
    st.markdown("".join(parts), unsafe_allow_html=True)


def render_highlighted_code(source_text: str, start_line: int, end_line: int) -> None:
    """Render Python source code with line numbers and red highlighting on [start_line..end_line]."""
    lines = source_text.splitlines()
    html_lines: list[str] = ['<div class="code-box">']
    for idx, text in enumerate(lines, start=1):
        is_hl = start_line <= idx <= end_line
        row_cls = "code-line code-line-hl" if is_hl else "code-line"
        escaped_text = html.escape(text) if text else "&nbsp;"
        html_lines.append(
            f'<div class="{row_cls}"><span class="code-ln">{idx}</span><span>{escaped_text}</span></div>'
        )
    html_lines.append("</div>")
    st.markdown("".join(html_lines), unsafe_allow_html=True)


def render_dependency_svg(changed_file: str, impact: ImpactReport) -> None:
    """Render a clean zero-dependency inline SVG graph of affected modules and tests."""
    columns: list[tuple[str, list[str], str, str]] = [
        ("Changed File", [changed_file], "#FEF3C7", "#D97706"),
        ("Direct Dependents", impact.direct_dependents or ["(none)"], "#DBEAFE", "#2563EB"),
        ("Indirect Dependents", impact.indirect_dependents or ["(none)"], "#EDE9FE", "#7C3AED"),
        ("Related Tests", impact.related_tests or ["(none)"], "#DCFCE7", "#16A34A"),
    ]

    max_rows = max(len(col[1]) for col in columns)
    width = 920
    height = max(210, 80 + max_rows * 56)
    col_x = [30, 255, 480, 705]
    box_w = 185
    box_h = 38

    svg: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;">',
        "<defs>"
        '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#64748B"/>'
        "</marker>"
        "</defs>",
    ]

    node_centers: list[list[tuple[int, int]]] = []
    for c_idx, (title, items, fill, stroke) in enumerate(columns):
        x = col_x[c_idx]
        svg.append(
            f'<text x="{x + box_w // 2}" y="28" text-anchor="middle" '
            f'font-family="sans-serif" font-size="13" font-weight="700" fill="#334155">{html.escape(title)}</text>'
        )
        centers: list[tuple[int, int]] = []
        for r_idx, item in enumerate(items):
            y = 48 + r_idx * 54
            is_empty = item == "(none)"
            box_fill = "#F8FAFC" if is_empty else fill
            box_stroke = "#CBD5E1" if is_empty else stroke
            label = html.escape(Path(item).name if item != "(none)" else item)
            if len(item) > 22 and "/" in item:
                label = html.escape(item[-22:])
            svg.append(
                f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="7" '
                f'fill="{box_fill}" stroke="{box_stroke}" stroke-width="1.5"/>'
            )
            svg.append(
                f'<text x="{x + box_w // 2}" y="{y + 24}" text-anchor="middle" '
                f'font-family="monospace" font-size="11.5" fill="#0F172A">{label}</text>'
            )
            if not is_empty:
                centers.append((x, y + box_h // 2))
        node_centers.append(centers)

    # Connect populated columns left-to-right with clean arrows.
    populated_cols = [idx for idx, centers in enumerate(node_centers) if centers]
    for i in range(len(populated_cols) - 1):
        left_col = populated_cols[i]
        right_col = populated_cols[i + 1]
        for lx, ly in node_centers[left_col]:
            for rx, ry in node_centers[right_col]:
                svg.append(
                    f'<line x1="{lx + box_w}" y1="{ly}" x2="{rx - 3}" y2="{ry}" '
                    f'stroke="#94A3B8" stroke-width="1.5" marker-end="url(#arrow)"/>'
                )

    svg.append("</svg>")
    st.markdown("".join(svg), unsafe_allow_html=True)
