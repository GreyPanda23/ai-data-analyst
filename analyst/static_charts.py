"""Draw the interactive charts as pictures for Word.

Plotly can only export pictures by starting a web browser, which is slow and often missing on servers.
Our charts use just bars and lines, so matplotlib redraws them from the same figure.
"""

import io
import re
from math import ceil

import matplotlib
import numpy as np
import plotly.graph_objects as go

matplotlib.use("Agg")   # draw to memory, without opening a window
import matplotlib.dates as mdates
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator

from analyst.charts import AXIS, BLUE, GRID, INK, INK_2, SURFACE
from analyst.eda import _short

WIDTH = 6.5   # inches, the text width of the Word page


def to_png(figure: go.Figure) -> bytes:
    traces: dict[str, list] = {}
    for trace in figure.data:
        traces.setdefault(getattr(trace, "xaxis", None) or "x", []).append(trace)
    columns = min(3, len(traces))
    rows = ceil(len(traces) / columns)
    height = 2.1 * rows + 0.3 if len(traces) > 1 else min(4.0, max(1.3, figure.layout.height / 115))
    canvas = Figure(figsize=(WIDTH, height), dpi=200, facecolor=SURFACE, layout="constrained")
    axes = np.atleast_1d(canvas.subplots(rows, columns)).ravel()
    titles = [a.text for a in figure.layout.annotations] if len(traces) > 1 else []
    for n, group in enumerate(traces.values()):
        _draw(axes[n], group, figure, small=len(traces) > 1)
        if titles:
            axes[n].set_title(_plain(titles[n]), fontsize=8, color=INK)
    for unused in axes[len(traces):]:
        unused.set_visible(False)
    buffer = io.BytesIO()
    canvas.savefig(buffer, format="png")
    return buffer.getvalue()


def _draw(ax, traces: list, figure: go.Figure, small: bool) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=INK_2, labelsize=7 if small else 8, length=0)
    ax.set_axisbelow(True)
    horizontal = traces[0].type == "bar" and traces[0].orientation == "h"
    stacked = figure.layout.barmode == "stack"
    start: dict[str, float] = {}
    for trace in traces:
        if trace.type == "bar":
            _bars(ax, trace, horizontal, stacked, start, small)
        else:
            _line(ax, trace)

    if horizontal:
        ax.invert_yaxis() if stacked else None
        ax.spines["bottom"].set_visible(False)
        ax.set_xticks([])
        ax.margins(x=0 if stacked else 0.12)
    elif small:
        ax.set_yticks([])
        ax.margins(y=0.18)
        ax.axhline(0, color=AXIS, linewidth=0.8)
        ax.spines["bottom"].set_visible(False)
    else:
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v).replace(".00", "").replace(".0", "")))
        ax.margins(y=0.12)
        if all(float(v) >= 0 for trace in traces for v in trace.y):
            ax.set_ylim(bottom=0)
        if isinstance(traces[0].x[0], (int, float)):
            ax.xaxis.set_major_locator(MaxNLocator(8, integer=True))
    for shape in figure.layout.shapes:      # the dashed line at a sudden change
        ax.axvline(np.datetime64(shape.x0), color=INK_2, linewidth=1.2, linestyle=(0, (5, 3)))
    if figure.layout.shapes:
        note = figure.layout.annotations[0]
        ax.annotate(note.text, (np.datetime64(note.x), 1), xycoords=("data", "axes fraction"), xytext=(4, -8),
                    textcoords="offset points", fontsize=8, color=INK_2)
    if title := figure.layout.xaxis.title.text:
        ax.set_xlabel(title, fontsize=8, color=INK_2)
    if figure.layout.showlegend:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncols=3, frameon=False, fontsize=7.5, labelcolor=INK_2,
                  handlelength=1, handleheight=1, borderaxespad=0.2)


def _bars(ax, trace, horizontal: bool, stacked: bool, start: dict, small: bool) -> None:
    places, sizes = (trace.y, trace.x) if horizontal else (trace.x, trace.y)
    numeric = not isinstance(places[0], str)         # a histogram has numbers on its axis
    places = [p if numeric else _plain(p) for p in places]
    sizes = [float(s) for s in sizes]
    colour = trace.marker.color or BLUE
    colour = colour if isinstance(colour, str) else list(colour)
    width = trace.width if trace.width is not None else 0.6
    width = list(width) if numeric and not isinstance(width, (int, float)) else (0.5 if stacked or small else width)
    base = [start.get(p, 0.0) for p in places] if stacked else [0.0] * len(places)
    name = _plain(trace.name) if trace.name else None
    if horizontal:
        bars = ax.barh(places, sizes, height=width, left=base, color=colour, label=name, edgecolor=SURFACE, linewidth=1 if stacked else 0)
    else:
        bars = ax.bar(places, sizes, width=width, color=colour, label=name)
    if trace.text is not None:
        dark = colour == "#f2a600"
        ax.bar_label(bars, labels=[str(t) for t in trace.text], label_type="center" if stacked else "edge",
                     padding=0 if stacked else 3, fontsize=7 if small else 8, color=("#0b0b0b" if dark else "#ffffff") if stacked else INK)
    for place, size in zip(places, sizes):
        start[place] = start.get(place, 0.0) + size


def _line(ax, trace) -> None:
    x, y = list(trace.x), [float(v) for v in trace.y]
    if not isinstance(x[0], (int, float, str)):
        x = np.array(x, dtype="datetime64[D]")
        if len(x) > 1:
            locator = mdates.AutoDateLocator(maxticks=9)
            ax.xaxis.set_major_locator(locator)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
    colour = trace.line.color or trace.marker.color or BLUE
    ax.plot(x, y, color=colour, linewidth=1.6 if "lines" in trace.mode else 0, label=_plain(trace.name) if trace.name else None,
            marker="o" if "markers" in trace.mode else None, markersize=5, markeredgecolor=SURFACE, markeredgewidth=1)
    if trace.text is not None:
        ax.annotate(str(trace.text[0]), (x[-1], y[-1]), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=8, color=INK)


def _plain(text: str) -> str:
    return re.sub(r"<br\s*/?>", "\n", str(text))
