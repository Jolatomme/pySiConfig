# -*- coding: utf-8 -*-
"""Point d'entrée unique de pySiConfig.

Sans argument, l'application démarre en mode graphique. Dès qu'un argument
est fourni, elle reste en ligne de commande.
"""

from __future__ import annotations

import sys


def main(argv=None):
    """Lance l'interface graphique ou la ligne de commande selon les arguments."""
    args = list(sys.argv[1:] if argv is None else argv)

    if args:
        from .protocol import main as cli_main

        return cli_main(args)

    from .app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
