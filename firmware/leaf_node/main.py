# Runs at power-on. The leaf node's code is in leaf_hw.py (pins, Wi-Fi, web
# server), leaf_logic.py (the arithmetic) and leaf_diary.py (what it remembers);
# its settings are in config.py.
import time

import machine

import leaf_hw

try:
    leaf_hw.run()
except Exception as error:      # anything unexpected: say what, then restart cleanly
    print("Leaf node stopped:", repr(error))
    time.sleep(10)              # time to read the message, or press Ctrl-C to stay stopped
    machine.reset()
