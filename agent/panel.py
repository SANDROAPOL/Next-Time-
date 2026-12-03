from __future__ import annotations

import argparse
import logging
import os

from .agent import HOME


def main() -> None:
    parser = argparse.ArgumentParser(description="Panel de escritorio de Time Tracker")
    parser.add_argument("--url", required=True)
    args = parser.parse_args()

    os.makedirs(HOME, exist_ok=True)
    logging.basicConfig(
        filename=os.path.join(HOME, "panel.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )

    try:
        import webview

        screen = webview.screens[0]
        width, height = 440, 480
        webview.create_window(
            "Tempo · Panel de tiempo",
            args.url,
            width=width,
            height=height,
            x=screen.x + screen.width - width - 24,
            y=screen.y + screen.height - height - 80,
            screen=screen,
            min_size=(360, 320),
            background_color="#f5f6f8",
            zoomable=True,
            on_top=True,
        )
        webview.start(gui="edgechromium")
    except Exception:
        logging.exception("No se pudo iniciar el panel de escritorio")
        raise


if __name__ == "__main__":
    main()
