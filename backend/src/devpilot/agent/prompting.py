from functools import cache
from importlib.resources import files
from string import Template


@cache
def _template(name: str) -> Template:
    path = files("devpilot.agent") / "prompts" / f"{name}.txt"
    return Template(path.read_text(encoding="utf-8"))


def render(name: str, **values: str) -> str:
    return _template(name).substitute(values)


def wrap_untrusted(boundary: str, text: str) -> str:
    return f"<{boundary}>\n{text}\n</{boundary}>"
