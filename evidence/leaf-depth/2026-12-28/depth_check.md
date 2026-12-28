# Leaf node depth check (static)

2026-12-28 13:42 UTC. Leaf address left out (Raspberry Pi Pico 2 W with RP2350), dry baseline 31.4 cm, 8 readings per level.

Water depths set with a ruler in a straight-sided tub, still water only. Error = mean sensor depth minus ruler depth. Modelled on the static tests in Bond et al. (2026), Creating a digital smart flood warning system for surface water flooding in West Yorkshire: Laboratory Report, V1.0, University of Leeds (iCASP). A bench check of this leaf, not a certified calibration.

| Ruler depth (cm) | Readings | Mean sensor depth (cm) | Mean error (cm) | SD (cm) | Error range (cm) |
|---:|---:|---:|---:|---:|---:|
| 0.0 | 8 | 0.00 | +0.00 | 0.00 | +0.00 to +0.00 |
| 0.9 | 8 | 0.76 | -0.14 | 0.41 | -0.40 to +0.70 |
| 1.9 | 8 | 1.80 | -0.10 | 0.00 | -0.10 to -0.10 |
| All levels | 24 | | -0.08 | 0.23 | -0.40 to +0.70 |

Measurements with no depth, retried: 0. The SD in the last row is of all the errors together.

![Sensor depth against ruler depth](depth_check.png)

The 0.0 row is the empty box, so 16 of the 24 readings are readings of water.

Left out of the table, kept in `depth_check.json`: a first series at 1.9 cm, disturbed while the water
settled. It read 1.1 to 7.4 cm and was measured again about a minute later. What was measured, how, and what
this does not show: [README.md](README.md).
