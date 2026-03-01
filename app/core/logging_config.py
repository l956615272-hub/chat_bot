import logging
import logging.config
import os

from app.core.config import settings


def setup_logging() -> None:
    log_file = settings.LOG_FILE
    log_dir = os.path.dirname(log_file)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    log_level = settings.LOG_LEVEL.upper()
    config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "format": "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            }
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "default",
                "level": log_level,
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "formatter": "default",
                "level": log_level,
                "filename": log_file,
                "encoding": "utf-8",
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
            },
        },
        "root": {
            "level": log_level,
            "handlers": ["console", "file"],
        },
        "loggers": {
            "uvicorn": {"level": log_level, "handlers": ["console", "file"], "propagate": False},
            "uvicorn.error": {"level": log_level, "handlers": ["console", "file"], "propagate": False},
            "uvicorn.access": {"level": log_level, "handlers": ["console", "file"], "propagate": False},
            "fastapi": {"level": log_level, "handlers": ["console", "file"], "propagate": False},
        },
    }
    logging.config.dictConfig(config)

