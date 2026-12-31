"""Tests never touch the real database."""
import os
import tempfile

os.environ["SKYWAY_DATA_DIR"] = tempfile.mkdtemp(prefix="skyway-test-")
