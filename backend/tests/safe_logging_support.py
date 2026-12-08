"""Restore process-global logging state after testing the production bootstrap."""

import io
import logging
import sys
import threading
import warnings

import pytest

from laicai.platform.safe_logging import configure_safe_logging


@pytest.fixture
def safe_logs():
    def snapshot(logger):
        return (
            logger.level,
            logger.handlers[:],
            logger.filters[:],
            logger.propagate,
            logger.disabled,
        )

    root = logging.getLogger()
    saved_root = snapshot(root)
    saved_loggers = {
        name: snapshot(logger)
        for name, logger in list(logging.root.manager.loggerDict.items())
        if isinstance(logger, logging.Logger)
    }
    saved_hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    saved_warnings = (warnings.showwarning, logging._warnings_showwarning)
    saved_raise = logging.raiseExceptions
    saved_last_resort = logging.lastResort
    stream = io.StringIO()
    configure_safe_logging(stream=stream)
    try:
        yield stream
    finally:

        def restore(logger, values):
            level, handlers, filters, logger.propagate, logger.disabled = values
            logger.handlers[:] = handlers
            logger.filters[:] = filters
            # setLevel invalidates logging's isEnabledFor caches as well.
            logger.setLevel(level)

        restore(root, saved_root)
        for name, logger in list(logging.root.manager.loggerDict.items()):
            if isinstance(logger, logging.Logger):
                restore(logger, saved_loggers.get(name, (0, [], [], True, False)))
        sys.excepthook, threading.excepthook, sys.unraisablehook = saved_hooks
        warnings.showwarning, logging._warnings_showwarning = saved_warnings
        logging.raiseExceptions = saved_raise
        logging.lastResort = saved_last_resort
