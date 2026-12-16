# Leaf node settings.
#
# Copy this file to config.py, fill in your Wi-Fi name and password, then copy
# config.py to the Pico with the other files (docs/leaf_node.md, step 5).
# config.py is git-ignored: never commit it, because it holds your password.

# Wi-Fi: a 2.4 GHz network with an ordinary password (a home router or a
# phone hotspot). Networks with a username as well, such as eduroam, will
# not work.
WIFI_SSID = ""                 # the network's name, between the quotes
WIFI_PASSWORD = ""             # its password, between the quotes
COUNTRY = "GB"                 # radio rules for the UK
HOSTNAME = "climate-leaf"      # many networks also reach it as climate-leaf.local

# Pins: GP numbers, not the physical pin numbers printed in the wiring table.
TRIG_PIN = 27                  # GP27, physical pin 32: ultrasonic Trig
ECHO_PIN = 26                  # GP26, physical pin 31: ultrasonic Echo
RAIN_PIN = 21                  # GP21, physical pin 27: one rain-gauge wire

# Calibration (docs/leaf_node.md, step 8).
DRY_DISTANCE_CM = 50.0         # sensor face to the dry ground (or normal water surface)
MM_PER_TIP = 0.2794            # rain per bucket tip; measure yours with a jug
AIR_TEMP_C = 15.0              # usual air temperature at the site (sets the speed of sound)

# Measurement. The defaults suit both the HC-SR04P and the RCWL-1601.
MIN_CM = 3.0                   # nearer than this is the sensor's blind zone
MAX_CM = 400.0                 # further than this is out of range
PINGS = 5                      # pings per measurement; the median is used
MEASURE_EVERY_S = 2            # seconds between measurements
DEBOUNCE_MS = 500              # a rain-switch closure this soon after a counted tip is a bounce
