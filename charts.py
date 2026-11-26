"""PNG chart rendering for the Telegram bot.

Uses the matplotlib Figure/FigureCanvasAgg object API (never pyplot's global
state) so charts can be rendered concurrently from different async contexts.

Styling follows the project's dataviz skill: fixed categorical hue order,
status colors for up/down direction, system-sans typography, thin marks,
hairline recessive gridlines, and surface-color spacing instead of borders.
See ~/.claude-gor903/skills (dataviz) references/palette.md and
references/marks-and-anatomy.md for the source values applied below.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from models import CoinBalance, PriceChange

# --- dataviz skill: reference palette (light surface) -----------------------
SURFACE = "#fcfcfb"
PRIMARY_INK = "#0b0b0b"
SECONDARY_INK = "#52514e"
MUTED_INK = "#898781"
GRIDLINE = "#e1e0d9"
BASELINE_AXIS = "#c3c2b7"

# Status palette (fixed, never themed) — direction of price change.
STATUS_GOOD = "#0ca30c"
STATUS_CRITICAL = "#d03b3b"

# Categorical palette — fixed order, never cycled/reassigned by rank.
CATEGORICAL = [
    "#2a78d6",  # 1 blue
    "#eb6834",  # 2 orange
    "#1baf7a",  # 3 aqua
    "#eda100",  # 4 yellow
    "#e87ba4",  # 5 magenta
    "#008300",  # 6 green
    "#4a3aa7",  # 7 violet
    "#e34948",  # 8 red
]
OTHER_COLOR = MUTED_INK
MAX_CATEGORICAL_SLICES = 8

SANS_FONT = ["DejaVu Sans", "sans-serif"]


def _new_figure(figsize: tuple[float, float]) -> tuple[Figure, FigureCanvasAgg]:
    fig = Figure(figsize=figsize, dpi=150, facecolor=SURFACE)
    canvas = FigureCanvasAgg(fig)
    return fig, canvas


def _finish(fig: Figure, canvas: FigureCanvasAgg) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor=SURFACE)
    buf.seek(0)
    fig.clear()
    import matplotlib.pyplot as plt

    plt.close(fig)
    return buf


def _format_usd(value: float) -> str:
    """Cents-aware USD formatting — never forced scientific notation."""
    if value == 0:
        return "$0.00"
    abs_value = abs(value)
    sign = "-" if value < 0 else ""
    if abs_value >= 1000:
        return f"{sign}${abs_value:,.2f}"
    if abs_value >= 1:
        return f"{sign}${abs_value:,.2f}"
    # Sub-dollar values: keep enough significant digits to stay readable,
    # e.g. $0.0042 rather than 4.2e-03.
    text = f"{abs_value:.8f}".rstrip("0")
    if text.endswith("."):
        text += "00"
    decimals = len(text.split(".")[1])
    decimals = max(decimals, 2)
    return f"{sign}${abs_value:.{decimals}f}"


def render_price_trend(change: PriceChange) -> io.BytesIO:
    """Line chart of a coin's price series with direction-coded styling."""
    fig, canvas = _new_figure((8, 4.5))
    ax = fig.add_subplot(111)
    ax.set_facecolor(SURFACE)

    series = change.series
    timestamps = [point[0] for point in series]
    prices = [point[1] for point in series]
    times = [datetime.fromtimestamp(ts / 1000, tz=timezone.utc) for ts in timestamps]

    is_up = change.pct > 0
    is_flat = change.pct == 0
    color = MUTED_INK if is_flat else (STATUS_GOOD if is_up else STATUS_CRITICAL)

    ax.plot(
        times,
        prices,
        color=color,
        linewidth=2,
        solid_joinstyle="round",
        solid_capstyle="round",
        zorder=3,
    )
    ax.fill_between(times, prices, min(prices), color=color, alpha=0.10, zorder=1)
    # End marker: >=8px, filled with series color, 2px surface ring.
    ax.plot(
        times[-1],
        prices[-1],
        marker="o",
        markersize=8,
        markerfacecolor=color,
        markeredgecolor=SURFACE,
        markeredgewidth=2,
        zorder=4,
    )

    sign = "+" if change.pct > 0 else ("" if change.pct < 0 else "")
    title = f"{change.symbol}  {sign}{change.pct:.1f}%"
    ax.set_title(title, fontsize=16, fontweight="bold", color=PRIMARY_INK, family=SANS_FONT, loc="left", pad=28)
    ax.text(
        0.0,
        1.04,
        f"baseline {change.baseline:g} -> current {change.current:g}",
        transform=ax.transAxes,
        fontsize=10,
        color=SECONDARY_INK,
        family=SANS_FONT,
        ha="left",
        va="bottom",
    )

    ax.set_ylabel("Price", fontsize=10, color=MUTED_INK, family=SANS_FONT)
    ax.tick_params(axis="both", colors=MUTED_INK, labelsize=9)
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_family(SANS_FONT)

    fig.autofmt_xdate(rotation=0, ha="center")

    ax.grid(axis="y", color=GRIDLINE, linewidth=1, linestyle="-", zorder=0)
    ax.set_axisbelow(True)
    for spine_name, spine in ax.spines.items():
        if spine_name == "bottom":
            spine.set_color(BASELINE_AXIS)
            spine.set_linewidth(1)
        else:
            spine.set_visible(False)

    fig.tight_layout()
    return _finish(fig, canvas)


def render_allocation(balances: list[CoinBalance]) -> io.BytesIO:
    """Horizontal bar chart of portfolio allocation by USD value."""
    fig, canvas = _new_figure((8, 4.5))
    ax = fig.add_subplot(111)
    ax.set_facecolor(SURFACE)

    if not balances:
        ax.text(
            0.5,
            0.5,
            "No holdings",
            transform=ax.transAxes,
            fontsize=18,
            color=MUTED_INK,
            family=SANS_FONT,
            ha="center",
            va="center",
        )
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        fig.tight_layout()
        return _finish(fig, canvas)

    sorted_balances = sorted(balances, key=lambda b: b.usd_value, reverse=True)
    total = sum(b.usd_value for b in sorted_balances)

    if len(sorted_balances) > MAX_CATEGORICAL_SLICES:
        head = sorted_balances[: MAX_CATEGORICAL_SLICES - 1]
        tail = sorted_balances[MAX_CATEGORICAL_SLICES - 1 :]
        other_value = sum(b.usd_value for b in tail)
        plot_items = [(b.coin, b.usd_value) for b in head]
        plot_items.append((f"Other ({len(tail)})", other_value))
        colors = CATEGORICAL[: MAX_CATEGORICAL_SLICES - 1] + [OTHER_COLOR]
    else:
        plot_items = [(b.coin, b.usd_value) for b in sorted_balances]
        colors = CATEGORICAL[: len(plot_items)]

    labels = [item[0] for item in plot_items]
    values = [item[1] for item in plot_items]

    y_positions = range(len(plot_items))
    bar_height = 0.6  # <=24px-equivalent thickness, leaves surface-gap air between bars

    bars = ax.barh(
        list(y_positions),
        values,
        height=bar_height,
        color=colors,
        zorder=2,
    )

    ax.set_yticks(list(y_positions))
    ax.set_yticklabels(labels, fontsize=10, color=PRIMARY_INK, family=SANS_FONT)
    ax.invert_yaxis()

    max_value = max(values) if values else 0
    for bar, value in zip(bars, values):
        pct_share = (value / total * 100) if total else 0
        label_text = f"{_format_usd(value)} ({pct_share:.0f}%)"
        ax.text(
            bar.get_width() + max_value * 0.02,
            bar.get_y() + bar.get_height() / 2,
            label_text,
            va="center",
            ha="left",
            fontsize=9,
            color=SECONDARY_INK,
            family=SANS_FONT,
        )

    ax.set_xlim(0, max_value * 1.35 if max_value else 1)
    ax.set_title(
        "Portfolio allocation (USD)",
        fontsize=16,
        fontweight="bold",
        color=PRIMARY_INK,
        family=SANS_FONT,
        loc="left",
        pad=12,
    )
    ax.tick_params(axis="x", colors=MUTED_INK, labelsize=9)
    ax.tick_params(axis="y", length=0)
    for label in ax.get_xticklabels():
        label.set_family(SANS_FONT)

    ax.grid(axis="x", color=GRIDLINE, linewidth=1, linestyle="-", zorder=0)
    ax.set_axisbelow(True)
    for spine_name, spine in ax.spines.items():
        if spine_name == "left":
            spine.set_color(BASELINE_AXIS)
            spine.set_linewidth(1)
        else:
            spine.set_visible(False)

    fig.tight_layout()
    return _finish(fig, canvas)
