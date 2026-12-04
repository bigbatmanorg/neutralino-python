# specs/12 example 1, as written. Run: uv run python examples/hello_world/app.py
from neutralino import Application

app = Application(resources="./frontend/dist", title="Hello", width=1000, height=700)

@app.expose()
def get_users(department: str):
    return [{"department": department, "name": "Alice"}]

@app.expose(stream=True)
async def count(n: int):
    for i in range(n):
        yield i

if __name__ == "__main__":
    app.run()
