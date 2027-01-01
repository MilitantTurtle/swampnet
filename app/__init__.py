import os
import sys

if sys.argv[:1] == ["-m"]:                   # Swampnet itself is starting, before anything else of it is loaded
    from . import swap
    swap.recover(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
