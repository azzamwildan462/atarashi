import io
import sys

import pytest

from atarashi.cli import main


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setenv("ATARASHI_DATA", str(tmp_path))

    def call(command, stdin=""):
        monkeypatch.setattr(sys, "argv", ["atarashi", command])
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        return main()

    return call


def test_rejected_password_is_reported_as_not_set(run, capsys):
    assert run("set-password", "pendek\n") == 1
    assert "minimal 10" in capsys.readouterr().err
    assert run("has-password") == 1
    assert run("set-password", "cukup-panjang\n") == 0
    assert run("has-password") == 0
