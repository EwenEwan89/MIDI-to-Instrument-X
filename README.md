# MIDI to Instrument X (.ixp)

A simple, standalone Python tool that converts standard MIDI files—including CC data—directly into **Dreamtonics Instrument X (`.ixp`)** project files.

Since Instrument X's built-in MIDI import only reads note on/off and velocity, this converter bridges the gap for DAW users (Cubase, Logic, Reaper, etc.).

## Features & MIDI Mapping

* **CC1** → Dynamics (per-note time-weighted curves)
* **CC11** → Gain (or auto-generated from CC1 if CC11 is not present)
* **CC2** → Vibrato (or auto-generated from CC1 if CC2 is not present)
* **CC3** → Roughness
* **CC64** → Automatically connects notes held by the sustain pedal into seamless legato

<img width="344" height="193" alt="Skjermbilde 2026-12-30 212130" src="https://github.com/user-attachments/assets/5ce3bcb4-977d-4118-8eb9-db70360b5229" />


## How to Use

1. Make sure **Python 3** is installed (no extra packages needed).
2. Download `MIDI_to_Instrument_X.pyw` to any folder and double-click it to open.
3. Click the blue button, select your exported `.mid` file, and a ready-to-open `.ixp` project file will be created in the same folder.
4. Or download the exe file if you don't want to install Python.
