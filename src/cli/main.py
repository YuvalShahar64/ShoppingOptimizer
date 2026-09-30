import sys

import typer

app = typer.Typer(add_completion=False)


@app.command()
def main(
    city: str = typer.Option(..., "--city", help='Target city, e.g. "Tel Aviv".'),
    grocery_list: str = typer.Option(
        ..., "--list", help="Comma-separated free-text grocery items."
    ),
) -> None:
    # stdout is reserved for the JSON result; diagnostics go to stderr.
    print(f"city: {city}", file=sys.stderr)
    print(f"list: {grocery_list}", file=sys.stderr)
    raise typer.Exit()


if __name__ == "__main__":
    app()
