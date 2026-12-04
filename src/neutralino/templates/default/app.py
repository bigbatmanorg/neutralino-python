"""__NAME__: a neutralino-python application.

Run:   uv run neutralino run            (or: python app.py)
Watch: uv run neutralino run --watch
Build: uv run neutralino build
"""

from neutralino import Application, RpcContext

app = Application(
    resources="frontend", title="__TITLE__", width=900, height=640, config="neutralino.config.json"
)


@app.expose()
def greet(name: str) -> str:
    """Return a greeting (called from frontend/app.js)."""
    return f"Hello, {name}! (from Python)"


@app.expose(stream=True)
def count(n: int, ctx: RpcContext):
    """Stream the numbers 0..n-1 with progress."""
    for i in range(n):
        if ctx.cancelled:
            return
        ctx.progress(current=i + 1, total=n)
        yield i


if __name__ == "__main__":
    app.run()
