# -*- coding: utf-8 -*-
"""Tests de l'aiguillage unique GUI / ligne de commande de pySiConfig."""

import unittest
from unittest import mock

from pysiconfig import __main__ as launcher


class LauncherTests(unittest.TestCase):
    def test_no_argument_starts_gui(self):
        with mock.patch("pysiconfig.app.main", return_value=0) as gui_main:
            self.assertEqual(launcher.main([]), 0)

        gui_main.assert_called_once_with()

    def test_arguments_use_command_line(self):
        with mock.patch("pysiconfig.protocol.main", return_value=7) as cli_main:
            self.assertEqual(launcher.main(["--etat"]), 7)

        cli_main.assert_called_once_with(["--etat"])

    def test_arguments_are_copied_from_sys_argv(self):
        argv = ["pySiConfig", "--liste-ports"]
        with mock.patch("sys.argv", argv):
            with mock.patch("pysiconfig.protocol.main", return_value=0) as cli_main:
                self.assertEqual(launcher.main(), 0)

        cli_main.assert_called_once_with(["--liste-ports"])


if __name__ == "__main__":
    unittest.main()
