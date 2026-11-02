"""Logging setup: writes to both the console and a timestamped file in
output/logs/. INFO on console by default (DEBUG with --verbose); the file
always captures DEBUG so failed unattended runs can be diagnosed after the fact.
"""
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

LOGGER_NAME = "pipeline"


def setup_logging(out_dir, verbose=False):
    logs = Path(out_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    # run_pipeline.ps1 sets PIPELINE_LOG_FILE so every step of one nightly run
    # appends to a single file instead of each minting its own. Handlers open in
    # append mode, so the steps interleave cleanly in order.
    override = os.getenv("PIPELINE_LOG_FILE")
    if override:
        logfile = Path(override)
        logfile.parent.mkdir(parents=True, exist_ok=True)
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        logfile = logs / f"pipeline_{ts}.log"

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s",
                            "%Y-%m-%d %H:%M:%S")

    fh = logging.FileHandler(logfile, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    return logger, str(logfile)
