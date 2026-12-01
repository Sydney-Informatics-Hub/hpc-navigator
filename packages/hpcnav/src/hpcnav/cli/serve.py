"""``hpcnav serve``: the dashboard on this machine, at http://127.0.0.1:PORT/."""

from __future__ import annotations

import socket
from pathlib import Path

import click

from hpcnav.cli.output import fail

DEFAULT_PORT = 8765
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


STOP_WAIT_S = 3
"""How long Ctrl+C waits for open pages before it closes them and stops."""


@click.command()
@click.option("--port", type=int, default=DEFAULT_PORT, show_default=True, help="Port to use.")
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="Address to listen on. Only this machine (laptop mode).",
)
@click.option(
    "--web",
    "web",
    type=click.Path(file_okay=False, path_type=Path),
    help="Folder of built web pages (default: the ones inside the package).",
)
@click.option("--open/--no-open", "open_browser", default=False, help="Open it in a browser.")
def serve(port: int, host: str, web: Path | None, open_browser: bool) -> None:
    """Show the dashboard in your browser. It reads your clusters; it never acts on them."""
    if host not in LOOPBACK_HOSTS:
        fail(
            f"{host} would let other machines reach the dashboard; it listens on this "
            "machine only for now (a workspace mode with its own sign-in comes later)",
            as_json=False,
            fix="hpcnav serve --host 127.0.0.1",
        )
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if probe.connect_ex((host, port)) == 0:
            fail(
                f"port {port} is already in use (perhaps the dashboard is already running: "
                f"try http://{_url_host(host)}:{port}/)",
                as_json=False,
                fix=f"hpcnav serve --port {port + 1}",
            )

    import uvicorn

    from hpcnav.server import create_app

    app = create_app(static_dir=web, collect=True)
    url = f"http://{_url_host(host)}:{port}/"
    click.echo(f"HPC Navigator is running at {url}  (Ctrl+C to stop)")
    click.echo(
        "It reads your job lists every 30 s to 5 min, and while jobs run it brings in their "
        "events every 10 min with a free CPU-only check job."
    )
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    # An open page keeps its live-update stream open; without a limit, stopping would wait for
    # it forever (the process lingered after Ctrl+C, 2026-10-27). Then the stream is cut.
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        server_header=False,
        timeout_graceful_shutdown=STOP_WAIT_S,
    )


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host
