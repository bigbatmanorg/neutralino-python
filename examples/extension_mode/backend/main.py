# specs/12 example 3, as written. The runtime starts this file (see
# ../neutralino.config.json) and writes the connection bootstrap to stdin.
from neutralino import Extension
ext = Extension.from_stdin()
@ext.expose()
def calculate(a: int, b: int):
    return a + b
ext.run()
