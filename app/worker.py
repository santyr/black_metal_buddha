from __future__ import annotations

import logging
import time

from sqlalchemy.exc import OperationalError

from .db import SessionLocal, init_db
from .jobs import process_pending_jobs
from .settings import settings


logger = logging.getLogger(__name__)
POLL_SECONDS = 10
MAX_RETRY_SECONDS = 300


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logger.setLevel(logging.INFO)
    if settings.app_env != "production":
        init_db()
    retry = POLL_SECONDS
    while True:
        try:
            with SessionLocal() as session:
                process_pending_jobs(session)
        except OperationalError:
            if retry in (POLL_SECONDS, MAX_RETRY_SECONDS):
                logger.warning("Worker database operation failed. Retrying in %s seconds.", retry)
            time.sleep(retry)
            retry = min(retry * 2, MAX_RETRY_SECONDS)
            continue
        if retry > POLL_SECONDS:
            logger.info("Worker database connection recovered.")
            retry = POLL_SECONDS
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
