"""The Lab's log file outlives the container, stays small and never blocks."""

import logging
import queue
import re

import pytest

import debug_logger


@pytest.fixture
def log_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_LOG_DIR", str(tmp_path / "logs"))
    root = logging.getLogger()
    level = root.level
    yield tmp_path / "logs" / "lab.log"
    debug_logger._stop_log_file()
    root.setLevel(level)


def test_a_second_start_adds_to_the_same_file(log_file):
    for word in ("before the restart", "after the restart"):
        debug_logger.setup_logging()
        logging.getLogger("app").info(word)
        logging.getLogger("app").debug("too detailed for the file")
        debug_logger._stop_log_file()
    lines = log_file.read_text().splitlines()
    kept = [line for line in lines if "restart" in line]
    assert len(kept) == 2
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ \[app\] INFO  before the restart$", kept[0])
    assert not any("too detailed" in line for line in lines)


def test_setup_twice_writes_each_line_once(log_file):
    debug_logger.setup_logging()
    debug_logger.setup_logging()
    logging.getLogger("app").info("only once")
    debug_logger._stop_log_file()
    assert log_file.read_text().count("only once") == 1


def test_the_files_stay_under_the_size_limit(log_file, monkeypatch):
    monkeypatch.setattr(debug_logger, "LOG_FILE_MAX_BYTES", 2000)
    monkeypatch.setattr(debug_logger, "LOG_FILE_BACKUPS", 2)
    debug_logger.setup_logging()
    for n in range(200):
        logging.getLogger("app").info("line %03d", n)
    debug_logger._stop_log_file()
    files = list(log_file.parent.iterdir())
    assert len(files) == 3
    assert sum(f.stat().st_size for f in files) <= 3 * 2000
    assert "line 199" in log_file.read_text()


def test_a_full_queue_drops_the_line_and_does_not_wait():
    lines = queue.Queue(maxsize=1)
    handler = debug_logger._DroppingQueueHandler(lines)
    record = logging.LogRecord("app", logging.INFO, "x", 1, "hello", None, None)
    handler.handle(record)
    handler.handle(record)
    assert lines.qsize() == 1


def test_off_and_an_unusable_directory_leave_the_lab_running(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_LOG_DIR", "off")
    debug_logger.setup_logging()
    assert debug_logger._file_listener is None
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    monkeypatch.setenv("LAB_LOG_DIR", str(blocked / "logs"))
    debug_logger.setup_logging()
    assert debug_logger._file_listener is None
