"""Draw Figure 1, three ways to reach a cluster, for the paper and the website from one layout.

    uv run python tools/make_fig1.py

Writes, where the folders exist:

- paper/figures/fig1_then_now.svg, .pdf and .png: print style (Arial, grey with a blue accent),
  7 x 2.75 in, the acmart sigconf text width. PDF and PNG come from Chromium through Playwright
  in web/node_modules (run `npm ci` in web/ first).
- site/index.html: the same figure inline, between the fig1 markers, coloured by the site's CSS
  (the .fig1 rules in site/assets/css/site.css), so it follows the light and dark themes.

Units are points (504 pt = 7 in). Colour is never the only signal: the unchecked path is dashed,
the way around is dotted, and the bottom row says in words what checks a command.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAPER = ROOT / "paper" / "figures"
SITE = ROOT / "site" / "index.html"
PLAYWRIGHT = ROOT / "web" / "node_modules" / "playwright"

W, H = 504, 198
W_IN, H_IN = 7.0, 2.75

# Rows (box tops), box height, and the footer row
R1, R2, R3, BH = 28, 80, 136, 24
FOOT_Y, FOOT_H = 170, 24
LANE_W = 44

PAPER_CSS = """
.f1-bg{fill:#fff}
.f1-lane{fill:#f6f7f9}.f1-lane2{fill:#fff}
.f1-sep{stroke:#d5dae0;stroke-width:.6;stroke-dasharray:2 2;fill:none}
.f1-pt{font:700 8px Arial,Helvetica,sans-serif;fill:#57606a}
.f1-pt.f1-go{fill:#0b5cad}
.f1-lanel{font:700 5.6px Arial,Helvetica,sans-serif;fill:#8c959f;letter-spacing:.5px}
.f1-bx{fill:#f3f4f6;stroke:#c4c9cf;stroke-width:.7}
.f1-bx.f1-you{fill:#fff;stroke:#57606a;stroke-width:.9}
.f1-bx.f1-sch{fill:#e8ebef;stroke:#aab2bb}
.f1-bx.f1-hn{fill:#e6f0fa;stroke:#0b5cad;stroke-width:1.4}
.f1-bx.f1-chip{fill:#fff;stroke:#0b5cad;stroke-width:.8}
.f1-t{font:700 7.6px Arial,Helvetica,sans-serif;fill:#1f2328}
.f1-t.f1-go{fill:#0b4a8b}
.f1-s{font:400 6.5px Arial,Helvetica,sans-serif;fill:#57606a}
.f1-s.f1-acc,.f1-s.f1-go{fill:#0b5cad;font-weight:700}
.f1-s.f1-warn{fill:#8a5a00}
.f1-code{font:400 6.5px Menlo,Consolas,monospace;fill:#1f2328}
.f1-ar{stroke:#8c959f;stroke-width:.9;fill:none}
.f1-ar.f1-acc{stroke:#0b5cad;stroke-width:1.2}
.f1-ar.f1-dash{stroke-dasharray:3.5 2.2}
.f1-ar.f1-dot{stroke-dasharray:.1 2.2;stroke-linecap:round;stroke-width:1.2}
.f1-hd{fill:#8c959f}.f1-hd.f1-acc{fill:#0b5cad}
.f1-ic{fill:none;stroke:#57606a;stroke-width:.8;stroke-linecap:round;stroke-linejoin:round}
.f1-ic.f1-acc,.f1-ic.f1-go{stroke:#0b5cad}
.f1-foot{fill:#f3f4f6}.f1-foot.f1-warn{fill:#fff6e0}.f1-foot.f1-go{fill:#e6f0fa}
"""

DESC = (
    "Three ways to reach a cluster, in rows for you, your computer and the cluster. "
    "(a) Before agents, the researcher sends commands learned by hand to the scheduler and "
    "reads raw states back; commands are checked by the researcher. "
    "(b) An AI agent taught by a skill takes plain words and sends raw commands, checked only "
    "by its own judgement. "
    "(c) With HPC Navigator, the agent uses hpcnav and reads how-to pages; HPC Navigator sends "
    "tested commands, puts guards in each job on the cluster, shows the same facts on a "
    "dashboard the researcher checks, and asks the researcher, not the agent, to approve "
    "large requests in a system dialog. The agent still reads the scheduler directly, and a "
    "shell could act around HPC Navigator."
)


def c(*names: str) -> str:
    """Class attribute value: each name with the f1- prefix."""
    return " ".join(f"f1-{n}" for n in names)


class Fig:
    def __init__(self) -> None:
        self.out: list[str] = []

    def add(self, s: str) -> None:
        self.out.append(s)

    def text(self, x: float, y: float, s: str, cls: str = "s", anchor: str = "start") -> None:
        self.add(
            f'<text class="{c(*cls.split())}" x="{x:.1f}" y="{y:.1f}" '
            f'text-anchor="{anchor}">{s}</text>'
        )

    def lines(
        self,
        x: float,
        y: float,
        rows: list[str],
        cls: str = "s",
        anchor: str = "start",
        lead: float = 7.6,
    ) -> None:
        for i, r in enumerate(rows):
            self.text(x, y + i * lead, r, cls, anchor)

    def rect(self, x: float, y: float, w: float, h: float, cls: str, rx: float = 3) -> None:
        self.add(
            f'<rect class="{c(*cls.split())}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" '
            f'height="{h:.1f}" rx="{rx}"/>'
        )

    def arrow(
        self,
        pts: list[tuple[float, float]],
        cls: str = "ar",
        start: bool = False,
    ) -> None:
        d = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
        m = "url(#f1h-acc)" if "acc" in cls.split() else "url(#f1h)"
        both = f' marker-start="{m}"' if start else ""
        self.add(f'<path class="{c(*cls.split())}" d="{d}" marker-end="{m}"{both}/>')

    def icon(self, kind: str, x: float, y: float, cls: str = "ic") -> None:
        k = c(*cls.split())
        shapes = {
            "person": f'<circle cx="{x}" cy="{y - 1.9}" r="1.8"/>'
            f'<path d="M{x - 3.3} {y + 3.6} a3.3 3 0 0 1 6.6 0"/>',
            "agent": f'<path d="M{x - 3.8} {y - 3} h7.6 a.9 .9 0 0 1 .9 .9 v4 a.9 .9 0 0 1 -.9 .9 '
            f'h-4.2 l-2 1.9 v-1.9 h-1.4 a.9 .9 0 0 1 -.9 -.9 v-4 a.9 .9 0 0 1 .9 -.9z"/>'
            f'<path d="M{x - 1.8} {y - 1} v.01 M{x} {y - 1} v.01 M{x + 1.8} {y - 1} v.01" '
            f'stroke-width="1.2"/>',
            "rack": "".join(
                f'<rect x="{x - 3.8}" y="{y + dy}" width="7.6" height="2.2" rx=".4"/>'
                for dy in (-3.8, -1.1, 1.6)
            ),
            "compass": f'<circle cx="{x}" cy="{y}" r="3.9"/>'
            f'<path d="M{x} {y - 2.9} L{x + 1.1} {y} L{x} {y + 2.9} L{x - 1.1} {y} Z"/>',
            "dash": f'<rect x="{x - 4}" y="{y - 3.3}" width="8" height="6.6" rx=".6"/>'
            f'<path d="M{x - 4} {y - 1.6} h8 M{x - 2.2} {y + 2} v-1.6 M{x} {y + 2} v-2.6 '
            f'M{x + 2.2} {y + 2} v-1"/>',
            "doc": f'<path d="M{x - 2.8} {y - 3.8} h3.6 l2 2 v5.6 h-5.6 z M{x + 0.8} {y - 3.8} '
            f'v2 h2"/><path d="M{x - 1.6} {y} h3.2 M{x - 1.6} {y + 1.6} h3.2"/>',
            "fp": f'<path d="M{x - 3.2} {y + 1.2} c0-3.4 1.4-5 3.2-5 s3.2 1.6 3.2 4.6 '
            f"M{x - 1.9} {y + 3.4} c-.4-1 -.6-2 -.6-2.8 0-1.8 1.1-3 2.5-3 s2.4 1.3 2.4 3 "
            f'c0 1-.2 2-.6 2.8 M{x} {y - 0.4} c0 1.7 .3 3 .9 4.2"/>',
            "shield": f'<path d="M{x} {y - 3.9} l3.3 1.3 v2.4 c0 2-1.4 3.5-3.3 4.2 '
            f'-1.9-.7-3.3-2.2-3.3-4.2 v-2.4 z"/><path d="M{x - 1.3} {y + 0.1} l.9 .9 1.8-1.9"/>',
            "warn": f'<path d="M{x} {y - 3.6} L{x + 3.9} {y + 3.1} H{x - 3.9} Z"/>'
            f'<path d="M{x} {y - 1} v1.8 M{x} {y + 1.9} v.01"/>',
        }
        self.add(f'<g class="{k}">{shapes[kind]}</g>')

    def ibox(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        title: str,
        kind: str,
        cls: str = "bx",
        tcls: str = "t",
        icls: str = "ic",
    ) -> None:
        self.rect(x, y, w, h, cls)
        self.icon(kind, x + 9, y + h / 2, icls)
        self.text(x + 17, y + h / 2 + 2.7, title, tcls)

    def footer(self, x: float, w: float, kind: str, rows: list[str], tone: str) -> None:
        self.rect(x, FOOT_Y, w, FOOT_H, f"foot {tone}".strip())
        self.icon(kind, x + 10, FOOT_Y + FOOT_H / 2, f"ic {tone}".strip())
        y0 = FOOT_Y + FOOT_H / 2 + 2.4 - (len(rows) - 1) * 3.6
        self.lines(x + 19, y0, rows, f"s {tone}".strip(), lead=7.2)


def col_a(g: Fig, x0: float, w: float) -> None:
    bx, bw = x0 + 6, w - 12
    g.ibox(bx, R1, bw, BH, "Researcher", "person", "bx you")
    g.ibox(bx, R3, bw, BH, "Scheduler", "rack", "bx sch")
    xl, xr = x0 + 16, x0 + w - 16
    g.arrow([(xl, R1 + BH), (xl, R3)])
    g.arrow([(xr, R3), (xr, R1 + BH)])
    g.lines(xl + 5, R2 - 4, ["commands", "learned", "by hand"])
    g.lines(xr - 5, R2 + 22, ["raw", "states"], anchor="end")
    g.footer(bx, bw, "person", ["you, after", "learning it"], "")


def col_b(g: Fig, x0: float, w: float) -> None:
    bx, bw = x0 + 6, w - 12
    g.ibox(bx, R1, bw, BH, "Researcher", "person", "bx you")
    aw = bw * 0.52
    g.ibox(bx, R2, aw, BH, "AI agent", "agent")
    sx = bx + aw + 14
    g.ibox(sx, R2, bx + bw - sx, BH, "Skill", "doc")
    g.arrow([(sx, R2 + BH / 2), (bx + aw, R2 + BH / 2)])
    g.ibox(bx, R3, bw, BH, "Scheduler", "rack", "bx sch")
    xa = x0 + 18
    g.arrow([(xa, R1 + BH), (xa, R2)], start=True)
    g.text(xa + 5, R2 - 9, "plain words")
    g.arrow([(xa, R2 + BH), (xa, R3)], "ar dash")
    g.lines(xa + 5, R2 + BH + 12, ["raw commands, checked", "only by its own judgement"], "s warn")
    g.footer(bx, bw, "warn", ["only the agent's", "own judgement"], "warn")


def col_c(g: Fig, x0: float, w: float) -> None:
    lx, aw = x0 + 6, 70
    rw = 96
    rx = x0 + w - 6 - rw
    dw = 76
    dx = x0 + w - 6 - dw
    g.ibox(lx, R1, aw, BH, "Researcher", "person", "bx you")
    g.ibox(dx, R1, dw, BH, "Dashboard", "dash")
    g.ibox(lx, R2, aw, BH, "AI agent", "agent")
    g.ibox(rx, R2, rw, BH, "HPC Navigator", "compass", "bx hn", "t go", "ic go")
    # the scheduler, with the guards that run inside each job
    g.rect(lx, R3, w - 12, BH, "bx sch")
    g.icon("rack", lx + 9, R3 + BH / 2)
    g.text(lx + 17, R3 + BH / 2 + 2.7, "Scheduler", "t")
    xs = rx + 40
    cw = 86
    cx = xs - cw / 2
    g.rect(cx, R3 + 4, cw, BH - 8, "bx chip", 2)
    g.icon("shield", cx + 8, R3 + BH / 2, "ic go")
    g.text(cx + 15, R3 + BH / 2 + 2.3, "guards in each job", "s go")

    xa = lx + 14
    g.arrow([(xa, R1 + BH), (xa, R2)], start=True)
    g.text(xa + 5, R2 - 9, "plain words")
    mid = (lx + aw + rx) / 2
    g.arrow([(lx + aw, R2 + 8), (rx, R2 + 8)])
    g.text(mid, R2 + 5, "hpcnav", "code", "middle")
    g.arrow([(rx, R2 + 17), (lx + aw, R2 + 17)])
    g.text(mid, R2 + 27, "how-to pages", "s", "middle")
    xd = x0 + w - 20
    g.arrow([(xd, R2), (xd, R1 + BH)])
    g.text(xd - 5, R2 - 9, "same facts", "s", "end")
    g.arrow([(dx, R1 + BH / 2), (lx + aw, R1 + BH / 2)])
    g.text((lx + aw + dx) / 2, R1 + BH / 2 - 3, "checks", "s", "middle")
    # approval: from HPC Navigator to the researcher, outside the model
    g.arrow([(rx + 10, R2), (lx + aw - 8, R1 + BH)], "ar acc")
    g.icon("fp", rx - 2, R1 + BH + 13, "ic acc")
    g.lines(rx + 4, R1 + BH + 11, ["approval", "dialog"], "s acc", lead=7)
    g.arrow([(xs, R2 + BH), (xs, R3 + 4)])
    g.lines(xs + 5, R2 + BH + 12, ["tested", "commands"])
    g.arrow([(xa, R2 + BH), (xa, R3)])
    g.text(xa + 5, R2 + BH + 16, "reads")
    xo = lx + aw - 22
    g.arrow([(xo, R2 + BH), (xo, R3)], "ar dot")
    g.lines(xo + 5, R2 + BH + 16, ["a shell could", "act around it"])
    g.footer(
        lx,
        w - 12,
        "shield",
        ["tested code; large requests need", "your fingerprint or password"],
        "go",
    )


def draw(css: str | None) -> str:
    """The figure as SVG: with its own stylesheet for print, or bare classes for the site."""
    g = Fig()
    g.rect(0, 0, W, H, "bg", 0)
    lanes = [
        (17, 49, "lane", ["YOU"]),
        (66, 59, "lane2", ["YOUR", "COMPUTER"]),
        (125, 42, "lane", ["THE", "CLUSTER"]),
        (167, 31, "lane2", ["CHECKED", "BY"]),
    ]
    for y, h, cls, lab in lanes:
        g.rect(0, y, W, h, cls, 0)
        g.lines(4, y + h / 2 + 2 - (len(lab) - 1) * 3.3, lab, "lanel", lead=6.6)
    cols = [(LANE_W + 2, 98.0), (LANE_W + 106, 124.0), (LANE_W + 236, W - LANE_W - 236.0)]
    titles = ["(a) Before agents", "(b) An agent with a skill", "(c) With HPC Navigator"]
    for i, ((x, _), t) in enumerate(zip(cols, titles, strict=True)):
        g.text(x + 6, 12, t, "pt go" if i == 2 else "pt")
        if i:
            g.add(f'<path class="f1-sep" d="M{x - 4} 3 V{H - 3}"/>')
    col_a(g, *cols[0])
    col_b(g, *cols[1])
    col_c(g, *cols[2])

    head = '<path class="f1-hd{}" d="M0 0 L10 5 L0 10 z"/>'
    marker = (
        '<marker id="{}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5.2" '
        'markerHeight="5.2" orient="auto-start-reverse">{}</marker>'
    )
    defs = (
        "<defs>"
        + marker.format("f1h", head.format(""))
        + marker.format("f1h-acc", head.format(" f1-acc"))
        + "</defs>"
    )
    style = f"<style>{css}</style>" if css else ""
    size = f' width="{W}pt" height="{H}pt"' if css else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}"{size} role="img" '
        f'aria-labelledby="f1-title f1-desc"><title id="f1-title">Three ways to reach a '
        f'cluster</title><desc id="f1-desc">{DESC}</desc>{style}{defs}{"".join(g.out)}</svg>'
    )


RENDER_JS = """
const [pw, svgPath, pdfPath, pngPath, wIn, hIn] = process.argv.slice(2);
const { chromium } = require(pw);
const fs = require('fs');
(async () => {
  const svg = fs.readFileSync(svgPath, 'utf8');
  const html = `<!doctype html><html><head><style>@page{size:${wIn}in ${hIn}in;margin:0}
    html,body{margin:0}svg{display:block;width:${wIn}in;height:${hIn}in}</style></head>
    <body>${svg}</body></html>`;
  const browser = await chromium.launch();
  const page = await browser.newPage({ deviceScaleFactor: 300 / 96,
    viewport: { width: Math.ceil(wIn * 96), height: Math.ceil(hIn * 96) } });
  await page.setContent(html);
  await page.pdf({ path: pdfPath, width: `${wIn}in`, height: `${hIn}in`, printBackground: true,
    margin: { top: 0, right: 0, bottom: 0, left: 0 }, pageRanges: '1' });
  await page.locator('svg').screenshot({ path: pngPath });
  await browser.close();
})();
"""


def write_paper() -> None:
    svg = PAPER / "fig1_then_now.svg"
    svg.write_text(draw(PAPER_CSS))
    if not PLAYWRIGHT.exists():
        sys.exit(f"wrote {svg.name}; for the PDF, run `npm ci` in web/ so Playwright is there")
    with tempfile.TemporaryDirectory() as tmp:
        js = Path(tmp) / "render.cjs"
        js.write_text(RENDER_JS)
        subprocess.run(
            [
                "node",
                str(js),
                str(PLAYWRIGHT),
                str(svg),
                str(PAPER / "fig1_then_now.pdf"),
                str(PAPER / "fig1_then_now.png"),
                str(W_IN),
                str(H_IN),
            ],
            check=True,
        )
    print("wrote paper/figures/fig1_then_now.svg, .pdf and .png")


def write_site() -> None:
    page = SITE.read_text()
    pattern = re.compile(r"(<!-- fig1:start -->).*?(<!-- fig1:end -->)", re.S)
    if not pattern.search(page):
        sys.exit("site/index.html has no <!-- fig1:start --> ... <!-- fig1:end --> markers")
    page = pattern.sub(lambda m: m.group(1) + draw(None) + m.group(2), page)
    SITE.write_text(page)
    print("wrote the figure into site/index.html")


if __name__ == "__main__":
    if PAPER.is_dir():
        write_paper()
    if SITE.exists():
        write_site()
