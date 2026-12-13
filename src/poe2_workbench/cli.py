"""CLI entry point for PoE2 Research Workbench."""

from __future__ import annotations

import typer

from poe2_workbench import __version__

app = typer.Typer(
    name="workbench",
    help="PoE2 First-Principles Mechanics Research Workbench CLI.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """PoE2 First-Principles Mechanics Research Workbench."""


@app.command()
def version() -> None:
    """Print workbench version."""
    typer.echo(f"poe2-workbench {__version__}")


@app.command()
def doctor(
    probe_embedding: bool = typer.Option(
        True,
        "--probe-embedding/--no-probe-embedding",
        help="Send a tiny test request to the configured embedding server.",
    ),
) -> None:
    """Check Docker, Qdrant, WSL2 RAM, vendor repos, and embedding server health."""
    from poe2_workbench.doctor import run_doctor

    code = run_doctor(probe_embedding=probe_embedding)
    raise typer.Exit(code=code)
