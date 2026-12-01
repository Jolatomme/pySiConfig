# -*- coding: utf-8 -*-
"""pySiConfig — interface PySide6 pour les stations SPORTident BSM7 / BSM8.

Architecture MVC :

- ``pysiconfig.models``      : protocole, état de la station, table mémoire ;
- ``pysiconfig.views``       : fenêtre et widgets PySide6 ;
- ``pysiconfig.controllers`` : câblage des signaux entre modèle et vue.

Le dialogue série est repris de ``pysiconfig.protocol``.
"""

__version__ = "1.0.0"
