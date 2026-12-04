# Hybrid Chart

A `neutralino.ui` page with one hand-written custom component: an SVG bar chart in plain
JavaScript (`components/barchart.mjs`, loaded with `app.add_js_module`). Python owns the data
(props); a click on a bar emits `select` to Python, which pushes the selection back with
`chart.update(props=...)` and asks the page with `await chart.request("selection")`.
No Node and no build step.

```sh
python app.py                                   # needs the pinned runtime
python -m pytest tests --basetemp=$PWD/.pytest-tmp   # Xvfb + xdotool + ImageMagick import
```
