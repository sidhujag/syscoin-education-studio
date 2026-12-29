"""Disposable private disk for one operator's named agent slots."""
from pathlib import Path
from tempfile import TemporaryDirectory


def operator_directory(case):
    return Path(case.enterContext(TemporaryDirectory())).resolve()
