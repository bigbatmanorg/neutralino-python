# P04 open items (coordinator)

- Flake watch: after the charts merge one full UI run had 2 failures (one was
  tests/ui/test_behaviours_native.py::test_environment_responsive_hotkeys_idle_and_scroll)
  while two agents ran native tests in parallel; the file alone passed 4/4 and the full
  rerun passed 1471/1471. Re-check at the P04.09 gate without parallel load.
- Charts: legend click emits only (does not hide the series); point click for Funnel/
  Donut/Candlestick and legend for Funnel/Donut/Scatter wired but not natively tested.
