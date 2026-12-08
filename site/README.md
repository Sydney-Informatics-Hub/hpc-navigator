# Website

The HPC Navigator website, published to GitHub Pages by `.github/workflows/pages.yml`. Plain
HTML, CSS and JavaScript with no build step:

- `index.html`: the page, for researchers on any shared GPU cluster
- `assets/css/site.css`, `assets/js/site.js`: its styles and script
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
links in the page so browsers fetch the new files.

To regenerate `assets/img/og.png`, screenshot the top 1200 × 630 of `index.html` at twice the
scale, with the header hidden and reduced motion on.
