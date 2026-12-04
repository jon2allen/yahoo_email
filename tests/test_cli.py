import subprocess
import sys
from pathlib import Path

CLI_PATH = str(Path(__file__).resolve().parent.parent / "yahoo_email_cli.py")


def test_cli_help():
    res = subprocess.run([sys.executable, CLI_PATH, "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    assert "bulk-move" in res.stdout
    assert "create-folder" in res.stdout


def test_cli_bulk_move_help():
    res = subprocess.run([sys.executable, CLI_PATH, "bulk-move", "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    assert "--where" in res.stdout
    assert "--batch" in res.stdout
    assert "--batch-delay" in res.stdout


def test_cli_create_folder_help():
    res = subprocess.run([sys.executable, CLI_PATH, "create-folder", "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    assert "name" in res.stdout
