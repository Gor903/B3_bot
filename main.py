"""Thin entrypoint: load config, build the wired Application, start polling."""

import logging

from dotenv import load_dotenv

from bot import build_application
from config import Config

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# httpx logs full request URLs at INFO, which embed the bot token — keep it quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    load_dotenv()
    config = Config.from_env()
    app = build_application(config)
    app.run_polling()


if __name__ == "__main__":
    main()
