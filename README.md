# MIDI to Instrument X (.ixp)

A simple, standalone Python tool that converts standard MIDI files-including data—directly into Dreamtonics Instrument X project files.

Since Instrument X's built-in MIDI import only reads note on/off and velocity, this converter bridges the gap for DAW users (Cubase, Logic, Reaper, etc.).

## Features & MIDI Mapping

* **CC1     → Dynamics:** Mapped per note using a time-weighted average and relative dynamics curves.
* **CC11    → Gain (Loudness):** Mapped directly (`-12 dB` to `0 dB`). If CC11 is not present, Gain can be auto-generated from CC1 (`-12 dB` to `0 dB`).
* **CC2     → Vibrato:** Mapped directly (`0.0` to `2.0`). If CC2 is not present, natural Vibrato can be auto-generated from CC1 above a threshold.
* **CC3     → Roughness:** 
* **CC64    → Automatically connects notes held by the sustain pedal into seamless legato.

<img width="344" height="193" alt="image" src="https://github.com/user-attachments/assets/e3cc8464-d2fd-4333-8d56-61027d898082" />



1. Download `MIDI_to_Instrument_X.pyw`.
2. Double-click the file to open the window, select your exported `.mid` file, and a ready-to-open `.ixp` project file will be created in the same folder.
