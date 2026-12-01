# Website

The HPC Navigator website, published to GitHub Pages by `.github/workflows/pages.yml`. Plain
HTML, CSS and JavaScript with no build step:

- `index.html`: the main page, for researchers on any shared GPU cluster
- `apollo.html`: the page for University of Sydney researchers using Apollo
- `assets/css/site.css`, `assets/js/site.js`: shared by both pages
- `assets/img/`: the dashboard screenshot (demo data), the favicon and the social preview image

To preview locally:

```bash
python3 -m http.server 8090 --directory site
```

Figure 1 (three ways to reach a cluster) is drawn by `tools/make_fig1.py`, which writes it into
`index.html` between the `fig1` markers and also draws the paper's version; change it there,
not in the page (`uv run python tools/make_fig1.py`).

The pages work without JavaScript; it adds the hero animation, tabs, copy buttons
and the theme switch. After changing the CSS or JavaScript, raise the `?v=` number on their
links in both pages so browsers fetch the new files.

## Before launch

The pages are written as if 0.1.0 were released. Check or fill in:

- The arXiv link and `eprint` in `index.html` (search for `TODO`).
- The licence in both footers (Apache-2.0 is proposed, not yet chosen) and the "Open source"
  label in the hero.
- The repository URL (`github.com/Sydney-Informatics-Hub/hpc-navigator`) and the Pages URL in
  the `og:image` tags (`sydney-informatics-hub.github.io/hpc-navigator`).
- `uv tool install hpcnav` and `pip install hpcnav-job` only work once 0.1.0 is on PyPI.
- Apollo's numbers (540 researchers, 191 projects, 14 October 2026) are from the paper; update
  them with it.

To regenerate `assets/img/og.png`, screenshot the top 1200 × 630 of `index.html` at twice the
scale, with the header hidden and reduced motion on.
