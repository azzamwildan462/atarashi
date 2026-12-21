import io
import sys

import pytest

from atarashi.auth import authenticate
from atarashi.cli import main
from atarashi.db import connect


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setenv("ATARASHI_DATA", str(tmp_path))

    def call(*command, stdin=""):
        monkeypatch.setattr(sys, "argv", ["atarashi", *command])
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        return main()

    return call


def test_first_superadmin(run, capsys, tmp_path):
    assert run("has-superadmin") == 1
    assert run("create-superadmin", stdin="wildan\npendek\n") == 1
    assert "minimal 10" in capsys.readouterr().err
    assert run("has-superadmin") == 1
    assert run("create-superadmin", stdin="wildan\ncukup-panjang\n") == 0
    assert run("has-superadmin") == 0
    assert run("create-superadmin", stdin="lain\ncukup-panjang\n") == 1  # hanya boleh satu
    assert authenticate(connect(tmp_path / "atarashi.db"), "wildan", "cukup-panjang")


def test_forgotten_password_reset(run, tmp_path):
    run("create-superadmin", stdin="wildan\ncukup-panjang\n")
    assert run("set-password", "tidak-ada", stdin="sandi-yang-baru\n") == 1
    assert run("set-password", "Wildan", stdin="sandi-yang-baru\n") == 0
    assert authenticate(connect(tmp_path / "atarashi.db"), "wildan", "sandi-yang-baru")
