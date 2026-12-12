"""Terminal output helpers. Job titles, companies and error messages are untrusted text: they must never be
interpreted as Rich markup ("[m/w/d]" would vanish, "[/x]" raises MarkupError)."""

from rich.console import Console
from rich.markup import escape

console = Console()


def log(msg="") -> None:
    """Plain-text logger for pipeline callbacks (markup and highlighting off)."""
    console.print(str(msg), markup=False, highlight=False)


def esc(value) -> str:
    """Escape untrusted text before interpolating it into a Rich markup string or table cell."""
    return escape(str(value if value is not None else ""))
