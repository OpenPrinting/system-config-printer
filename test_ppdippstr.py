# SPDX-License-Identifier: GPL-2.0-or-later

import pytest

import ppdippstr


@pytest.mark.parametrize("choice", ["Black Only", "TriColor Only",
                                    "Photo Only"])
def test_installed_cartridge_labels(monkeypatch, choice):
    # Look at the untranslated strings, whatever the locale.
    monkeypatch.setattr("builtins._", lambda s: s)
    ppdippstr.init()
    assert ppdippstr.ppd.get(choice) == choice
