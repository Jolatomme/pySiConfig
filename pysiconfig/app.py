# -*- coding: utf-8 -*-
"""Point d'entrée de l'interface graphique pySiConfig."""

from __future__ import annotations

import sys


def main(argv=None):
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("Le module 'PySide6' est manquant.\n"
              "Installez les dependances avec :  "
              "python3 -m pip install -r requirements.txt")
        return 1

    from .models.station import MSG_PYSERIAL, PYSERIAL_AVAILABLE

    if not PYSERIAL_AVAILABLE:
        print(MSG_PYSERIAL)
        return 1

    from .controllers.main_controller import MainController
    from .models.station_model import StationModel
    from .views.main_window import MainWindow

    app = QApplication(sys.argv if argv is None else list(argv))
    app.setApplicationName("pySiConfig")
    app.setApplicationDisplayName("pySiConfig — Station SPORTident BSM7 / BSM8")
    app.setOrganizationName("CO MeOS")

    model = StationModel()
    view = MainWindow()
    controller = MainController(model, view)
    app.aboutToQuit.connect(controller.shutdown)

    view.show()
    return app.exec()
