# System monitor

Python reads `computer.get_memory_info`, `get_cpu_info`, `get_os_info` and `get_displays` through the native wrappers and streams memory usage to the page. Breaking out of the page's `for await` loop cancels the Python async generator (credit-based stream, see specs/05).

```bash
uv run python examples/monitor/app.py
```
