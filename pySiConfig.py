#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lance pySiConfig sans installation.

Usage :
    python pySiConfig.py          # interface graphique
    python pySiConfig.py --etat   # ligne de commande
"""

import sys

from pysiconfig.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
