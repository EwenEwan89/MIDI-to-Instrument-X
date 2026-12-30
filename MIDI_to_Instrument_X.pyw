import json
import os
import struct
import bisect
import time
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox

BPQ = 705600000
AUTO_GAIN_MIN_DB = -12.0  # Gain at CC1 = 0 when generated from CC1

# ---------------------------------------------------------------------------
# MIDI reading
# ---------------------------------------------------------------------------

def read_vl(data, pos, end=None):
    """Read a MIDI variable-length quantity, respecting the track boundary."""
    if end is None:
        end = len(data)

    value = 0
    for _ in range(4):  # MIDI VLQs are at most four bytes
        if pos >= end:
            raise ValueError("Unexpected end of MIDI data while reading VLQ.")
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            return value, pos

    raise ValueError("Invalid MIDI variable-length quantity (more than 4 bytes).")

def apply_sustain_pedal(notes, cc64_events, track_end_tick=0, ppq=480):
    """
    Finds intervals where the sustain pedal is held down (CC64 > 0 until CC64 == 0)
    and connects all notes inside that interval into seamless legato.
    If the pedal is still held down when the MIDI clip ends right after the
    last note, extends the final note by at least 2 beats (ppq * 6).
    """
    if not notes or not cc64_events:
        return notes

    raw_intervals = []
    down_tick = None
    for tick, val in sorted(cc64_events, key=lambda x: x[0]):
        if val > 0 and down_tick is None:
            down_tick = tick
        elif val == 0 and down_tick is not None:
            if tick > down_tick:
                raw_intervals.append((down_tick, tick))
            down_tick = None

    if down_tick is not None:
        last_note_end = max(n[0] + n[1] for n in notes)
        end_of_song = max(track_end_tick, last_note_end + (ppq * 2))
        if end_of_song > down_tick:
            raw_intervals.append((down_tick, end_of_song))

    intervals = []
    for start_p, end_p in raw_intervals:
        if intervals and start_p - intervals[-1][1] <= 15:
            intervals[-1] = (intervals[-1][0], end_p)
        else:
            intervals.append((start_p, end_p))

    if not intervals:
        return notes

    def get_pedal_release(tick):
        for start_p, end_p in intervals:
            if start_p <= tick <= end_p:
                return end_p
        return None

    sorted_notes = sorted(notes, key=lambda n: (n[0], n[2]))
    extended_notes = []

    for i, (start, length, pitch) in enumerate(sorted_notes):
        end = start + length
        new_end = end

        release_tick = get_pedal_release(end)
        if release_tick is None:
            release_tick = get_pedal_release(start)

        if release_tick is not None and release_tick > end:
            new_end = release_tick

        if i + 1 < len(sorted_notes):
            next_start = sorted_notes[i + 1][0]
            if next_start > start and new_end > next_start:
                new_end = next_start

        extended_notes.append((start, new_end - start, pitch))

    return extended_notes
def parse_midi(midi_path, extend_sustain=True):
    with open(midi_path, "rb") as midi_file:
        data = midi_file.read()

    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Invalid MIDI file.")

    header_length = struct.unpack(">I", data[4:8])[0]
    if header_length < 6 or 8 + header_length > len(data):
        raise ValueError("Invalid MIDI header length.")

    _, track_count, division = struct.unpack(">HHH", data[8:14])

    if division & 0x8000:
        raise ValueError("SMPTE timing is not supported. Use standard PPQ/ticks.")
    if division == 0:
        raise ValueError("The MIDI file has an invalid PPQ value of zero.")

    pos = 8 + header_length
    tracks = []
    tempos, meters = {}, {}
    global_cc64 = []

    for track_number in range(track_count):
        if pos + 8 > len(data):
            raise ValueError(f"MIDI track {track_number + 1} is missing or truncated.")
        if data[pos:pos + 4] != b"MTrk":
            raise ValueError(f"Expected MTrk at MIDI track {track_number + 1}.")

        track_length = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        track_start = pos + 8
        track_end = track_start + track_length

        if track_end > len(data):
            raise ValueError(f"MIDI track {track_number + 1} is truncated.")

        pos = track_start
        absolute_tick = 0
        running_status = None

        name = ""
        has_relevant_data = False
        cc1, cc2, cc3, cc11, cc64, notes = [], [], [], [], [], []
        open_notes = {}

        while pos < track_end:
            delta, pos = read_vl(data, pos, track_end)
            absolute_tick += delta

            if pos >= track_end:
                break

            status_byte = data[pos]

            if status_byte & 0x80:
                pos += 1
                status = status_byte

                if 0x80 <= status < 0xF0:
                    running_status = status
                else:
                    running_status = None
            else:
                if running_status is None:
                    raise ValueError(
                        f"Invalid running status in MIDI track {track_number + 1}."
                    )
                status = running_status

            command = status & 0xF0

            if 0x80 <= status < 0xF0:
                channel = status & 0x0F

                if command in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                    if pos + 2 > track_end:
                        raise ValueError("Truncated two-byte MIDI event.")

                    data1, data2 = data[pos], data[pos + 1]
                    pos += 2

                    if command == 0xB0:
                        has_relevant_data = True
                        if data1 == 1:
                            cc1.append((absolute_tick, data2))
                        elif data1 == 2:
                            cc2.append((absolute_tick, data2))
                        elif data1 == 3:
                            cc3.append((absolute_tick, data2))
                        elif data1 == 11:
                            cc11.append((absolute_tick, data2))
                        elif data1 == 64:
                            cc64.append((absolute_tick, data2))
                            global_cc64.append((absolute_tick, data2))

                    elif command == 0x90 and data2 > 0:
                        has_relevant_data = True
                        open_notes.setdefault((channel, data1), []).append(absolute_tick)

                    elif command == 0x80 or (command == 0x90 and data2 == 0):
                        starts = open_notes.get((channel, data1))
                        if starts:
                            start = starts.pop(0)
                            if absolute_tick > start:
                                notes.append((start, absolute_tick - start, data1))

                elif command in (0xC0, 0xD0):
                    if pos + 1 > track_end:
                        raise ValueError("Truncated one-byte MIDI event.")
                    pos += 1

            elif status == 0xFF:
                if pos >= track_end:
                    raise ValueError("Truncated MIDI meta event.")

                meta_type = data[pos]
                pos += 1
                length, pos = read_vl(data, pos, track_end)

                if pos + length > track_end:
                    raise ValueError("MIDI meta event extends beyond its track.")

                if meta_type == 0x03:
                    decoded_name = data[pos:pos + length].decode(
                        "utf-8", errors="replace"
                    ).strip()
                    if decoded_name:
                        name = decoded_name

                elif meta_type == 0x51 and length == 3:
                    usec = int.from_bytes(data[pos:pos + 3], "big")
                    if usec:
                        tempos[absolute_tick] = round(60000000 / usec, 4)

                elif meta_type == 0x58 and length >= 2:
                    meters[absolute_tick] = (data[pos], 2 ** data[pos + 1])

                pos += length

            elif status in (0xF0, 0xF7):
                length, pos = read_vl(data, pos, track_end)
                if pos + length > track_end:
                    raise ValueError("MIDI SysEx event extends beyond its track.")
                pos += length

            elif status in (0xF1, 0xF3):
                if pos + 1 > track_end:
                    raise ValueError("Truncated MIDI system-common event.")
                pos += 1

            elif status == 0xF2:
                if pos + 2 > track_end:
                    raise ValueError("Truncated MIDI song-position event.")
                pos += 2

            elif status in (0xF6, 0xF8, 0xF9, 0xFA, 0xFB, 0xFC, 0xFD, 0xFE):
                pass

            else:
                raise ValueError(
                    f"Unsupported MIDI status 0x{status:02X} "
                    f"in track {track_number + 1}."
                )

        if has_relevant_data:
            tracks.append({
                "name": name or f"Track {len(tracks) + 1}",
                "c1": cc1,
                "c2": cc2,
                "c3": cc3,
                "c11": cc11,
                "c64": cc64,
                "end_tick": absolute_tick,
                "notes": notes,
            })

        pos = track_end

    if extend_sustain:
        for track in tracks:
            pedal_data = track["c64"] if track["c64"] else global_cc64
            if pedal_data and track["notes"]:
                track["notes"] = apply_sustain_pedal(
                    track["notes"], pedal_data, track["end_tick"], division
                )

    if not any(track["notes"] for track in tracks):
        raise ValueError("No notes found in the MIDI file.")

    return division, tracks, tempos, meters
# ---------------------------------------------------------------------------
# Time and CC conversion
# ---------------------------------------------------------------------------

def midi_tick_to_blick(tick, ppq):
    return int(round((tick / ppq) * BPQ))

def clean_cc_events(events):
    """
    Sort CC events and keep the last value at a duplicate MIDI tick.
    MIDI event order is retained for events sharing the same tick.
    """
    cleaned = {}
    for tick, value in events:
        cleaned[tick] = value
    return sorted(cleaned.items())

def b_pts(events, ppq, low, high, offset=0, threshold=0):
    """
    Convert MIDI CC events to Instrument X parameter points.

    Events before the Instrument X group start are discarded rather than
    collapsed onto time zero. If conversion creates duplicate positions,
    the last event at that position wins.
    """
    converted = {}

    for tick, value in clean_cc_events(events):
        blick = midi_tick_to_blick(tick, ppq) - offset
        if blick < 0:
            continue

        if value <= threshold:
            mapped_value = low
        else:
            mapped_value = low + (
                (value - threshold) / float(127 - threshold)
            ) * (high - low)

        converted[blick] = round(mapped_value, 4)

    points = []
    for blick in sorted(converted):
        points.extend([blick, converted[blick]])

    return points

def roughness_pts(events, ppq, offset=0):
    """
    Convert CC3 to Roughness (stored as "breathiness" in .ixp).

    CC 0 -> -2.0 (Clean), CC 64 -> 0.0 (neutral), CC 127 -> +2.0 (Rough).
    """
    points = b_pts(events, ppq, 0.0, 127.0, offset)
    for index in range(1, len(points), 2):
        value = points[index]
        span = 64.0 if value < 64 else 63.0
        points[index] = round((value - 64) / span * 2.0, 4)
    return points

def app_c1(notes, cc1_events, ppq, offset=0):
    """
    Apply CC1 to individual Instrument X notes.

    The note's base dynamic is the time-weighted mean of the CC1 curve
    over the note duration. The dynamics point values remain relative
    to that mean, preserving the original per-note curve shape.
    """
    if not notes or not cc1_events:
        return 0

    cc = [
        (midi_tick_to_blick(tick, ppq), value / 127.0)
        for tick, value in clean_cc_events(cc1_events)
    ]
    if not cc:
        return 0

    times = [item[0] for item in cc]
    values = [item[1] for item in cc]
    processed = 0

    for note in notes:
        if not isinstance(note, dict):
            continue

        start = note.get("onset", 0) + offset
        duration = note.get("duration", 0)

        if not isinstance(start, (int, float)) or not isinstance(
            duration, (int, float)
        ):
            continue
        if duration < 0:
            continue

        end = start + duration

        left_index = bisect.bisect_right(times, start) - 1
        if left_index < 0:
            start_value = values[0]
        else:
            start_value = values[left_index]

        first_inside = bisect.bisect_right(times, start)
        after_end = bisect.bisect_right(times, end)

        curve = [(start, start_value)]
        for event_time, event_value in cc[first_inside:after_end]:
            if start < event_time < end:
                curve.append((event_time, event_value))

        if duration == 0:
            base_dynamic = round(start_value, 6)
            relative_points = [0, 0.0]
        else:
            area = 0.0
            for index in range(len(curve)):
                segment_start = curve[index][0]
                segment_end = (
                    curve[index + 1][0]
                    if index + 1 < len(curve)
                    else end
                )
                if segment_end > segment_start:
                    area += (
                        (segment_end - segment_start) * curve[index][1]
                    )

            base_dynamic = round(area / duration, 6)

            end_index = bisect.bisect_right(times, end) - 1
            if end_index < 0:
                end_value = values[0]
            else:
                end_value = values[end_index]

            full_curve = list(curve)
            if full_curve[-1][0] != end:
                full_curve.append((end, end_value))
            else:
                full_curve[-1] = (end, end_value)

            relative_points = []
            for absolute_time, value in full_curve:
                relative_time = int(round(absolute_time - start))
                relative_value = round(value - base_dynamic, 6)

                if relative_points and relative_time == relative_points[-2]:
                    relative_points[-1] = relative_value
                else:
                    relative_points.extend([relative_time, relative_value])

        attributes = note.setdefault("attributes", {})
        attributes["dynamic"] = base_dynamic
        attributes["articulationsFixed"] = False
        note["dynamics"] = {
            "mode": "cubic",
            "points": relative_points,
        }
        processed += 1

    return processed
# ---------------------------------------------------------------------------
# Building the .ixp project
# ---------------------------------------------------------------------------

PARAMETERS = (
    "pitchDelta", "vibratoEnv", "loudness", "tension", "breathiness",
    "voicing", "gender", "toneShift", "mouthOpening",
)

def new_id():
    return str(uuid.uuid4())

def empty_takes():
    return {"activeTakeId": 0, "takes": [
        {"id": 0, "seedPitch": 0, "seedTimbre": 0, "liked": False}]}

def new_group(name):
    return {
        "name": name,
        "uuid": new_id(),
        "parameters": {p: {"mode": "linear", "points": []} for p in PARAMETERS},
        "pitchControls": [],
        "notes": [],
        "musicalScale": {"type": "Major", "root": "C"},
    }

def new_ref(group_id, end):
    return {
        "uuid": new_id(), "groupID": group_id,
        "blickAbsoluteBegin": 0, "blickAbsoluteEnd": end,
        "blickOffset": 0, "pitchOffset": 0,
        "mute": False, "isInstrumental": False,
        "voice": {}, "voicePresetName": "", "takes": empty_takes(),
        "timestampLMR": int(time.time() * 1000), "timestampLRSR": 0,
    }

def build_time(ppq, tempos, meters):
    tempos = dict(tempos)
    tempos.setdefault(0, 120.0)
    meters = dict(meters)
    meters.setdefault(0, (4, 4))

    meter_list = []
    bar, last_tick, bar_ticks = 0, 0, 0
    for tick, (num, den) in sorted(meters.items()):
        if bar_ticks:
            bar += int(round((tick - last_tick) / bar_ticks))
        meter_list.append({"index": bar, "numerator": num, "denominator": den})
        last_tick, bar_ticks = tick, ppq * 4 * num / den

    return {
        "meter": meter_list,
        "tempo": [{"position": midi_tick_to_blick(t, ppq), "bpm": bpm}
                  for t, bpm in sorted(tempos.items())],
        "startTimeSeconds": 0.0,
    }

def apply_cc(midi_track, group, ppq, auto_vibrato, auto_gain):
    parameters = group["parameters"]

    def put(name, points):
        if points:
            parameters[name] = {"mode": "linear", "points": points}

    app_c1(group["notes"], midi_track["c1"], ppq)
    if midi_track["c11"]:
        put("loudness", b_pts(midi_track["c11"], ppq, -48.0, 0.0))
    elif auto_gain:
        put("loudness", b_pts(midi_track["c1"], ppq, AUTO_GAIN_MIN_DB, 0.0))
    put("breathiness", roughness_pts(midi_track["c3"], ppq))
    if midi_track["c2"]:
        put("vibratoEnv", b_pts(midi_track["c2"], ppq, 0.0, 2.0))
    elif auto_vibrato:
        put("vibratoEnv", b_pts(midi_track["c1"], ppq, 0.0, 1.3, 0, 45))

def build_ixp(ppq, midi_tracks, tempos, meters,
              auto_vibrato=True, auto_gain=True):
    library, tracks = [], []
    colors = ["ff489ce5", "ffe5804a", "ff6abf69", "ffb56ad9"]

    for midi_track in midi_tracks:
        if not midi_track["notes"]:
            continue

        group = new_group(midi_track["name"])
        for start, length, pitch in sorted(midi_track["notes"]):
            onset = midi_tick_to_blick(start, ppq)
            group["notes"].append({
                "uuid": uuid.uuid4().hex[:16],
                "onset": onset,
                "duration": midi_tick_to_blick(start + length, ppq) - onset,
                "pitch": pitch,
                "detune": 0,
                "attributes": {"muted": False, "articulationsFixed": False},
                "takes": empty_takes(),
            })
        apply_cc(midi_track, group, ppq, auto_vibrato, auto_gain)
        library.append(group)

        end = max(n["onset"] + n["duration"] for n in group["notes"]) + 4 * BPQ
        main_group = new_group("main")
        main_ref = new_ref(main_group["uuid"], -1)
        main_ref["database"] = {"name": "", "backendType": "", "version": "-2"}

        number = len(tracks)
        tracks.append({
            "name": midi_track["name"],
            "dispColor": colors[number % len(colors)],
            "dispOrder": number,
            "renderEnabled": False,
            "mixer": {"gainDecibel": 0.0, "pan": 0.0, "mute": False,
                      "solo": False, "display": True},
            "mainGroup": main_group,
            "mainRef": main_ref,
            "groups": [new_ref(group["uuid"], end)],
        })

    return {
        "version": 204,
        "uuid": new_id(),
        "time": build_time(ppq, tempos, meters),
        "library": library,
        "tracks": tracks,
        "renderConfig": {
            "destination": "", "filename": "untitled", "numChannels": 2,
            "bitDepth": 24, "sampleRate": 48000, "exportMixDown": True,
            "exportPitch": False,
        },
    }

# ---------------------------------------------------------------------------
# Output file handling and processing
# ---------------------------------------------------------------------------

def make_output_path(midi_path):
    base = os.path.splitext(midi_path)[0]
    candidate = base + ".ixp"
    suffix = 1
    while os.path.exists(candidate):
        candidate = f"{base}_{suffix}.ixp"
        suffix += 1
    return candidate

def save_and_validate(ixp, output_path):
    temp_path = output_path + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as output_file:
            json.dump(
                ixp,
                output_file,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        with open(temp_path, "r", encoding="utf-8") as check_file:
            checked = json.load(check_file)
        if not isinstance(checked, dict):
            raise ValueError("The saved IXP JSON root is not an object.")
        os.replace(temp_path, output_path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

def process(midi_path, auto_vibrato=True, auto_gain=True, extend_sustain=True):
    ixp = build_ixp(*parse_midi(midi_path, extend_sustain=extend_sustain),
                    auto_vibrato=auto_vibrato, auto_gain=auto_gain)
    output_path = make_output_path(midi_path)
    save_and_validate(ixp, output_path)
    return output_path, ixp

# ---------------------------------------------------------------------------
# Tkinter interface
# ---------------------------------------------------------------------------

def main():
    rgb = (230, 242, 255)  # R, G, B (0-255) for background color
    BG = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"

    root = tk.Tk()
    root.title("MIDI to Instrument X (.ixp)")
    root.resizable(False, False)
    root.overrideredirect(True)
    root.configure(bg=BG, highlightthickness=1, highlightbackground="#93c5fd")

    def start_move(event):
        root._x, root._y = event.x, event.y

    def move_window(event):
        root.geometry(f"+{event.x_root - root._x}+{event.y_root - root._y}")

    root.bind("<Button-1>", start_move)
    root.bind("<B1-Motion>", move_window)

    auto_vibrato = tk.BooleanVar(value=True)
    auto_gain = tk.BooleanVar(value=True)
    extend_sustain = tk.BooleanVar(value=True)

    tk.Label(root, text="Create an Instrument X project from MIDI",
             font=("Segoe UI", 11, "bold"), bg=BG).pack(padx=30, pady=(16, 2))
    tk.Label(root, fg="#334155", bg=BG,
             text="CC1 -> Dynamics  |  CC11 -> Loudness  |  "
                  "CC2 -> Vibrato  |  CC3 -> Roughness").pack(padx=20)
    tk.Checkbutton(root, variable=auto_vibrato, bg=BG, activebackground=BG,
                   text="Auto-generate Vibrato from CC1 (when CC2 is not present)"
                   ).pack(pady=(10, 0))
    tk.Checkbutton(root, variable=auto_gain, bg=BG, activebackground=BG,
                   text="Auto-generate Gain from CC1 (when CC11 is not present)"
                   ).pack(pady=(0, 0))
    tk.Checkbutton(root, variable=extend_sustain, bg=BG, activebackground=BG,
                   text="Extend notes held by Sustain Pedal (CC64)"
                   ).pack(pady=(0, 10))

    def run():
        path = filedialog.askopenfilename(
            title="Select MIDI file",
            filetypes=[("MIDI files", "*.mid *.midi"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            output, ixp = process(
                path, auto_vibrato.get(), auto_gain.get(), extend_sustain.get()
            )
            lines = [f"{g['name']}: {len(g['notes'])} notes" for g in ixp["library"]]
            messagebox.showinfo(
                "Done!", "\n".join(lines) + f"\n\nSaved as:\n{output}")
        except Exception as error:
            messagebox.showerror("Error", str(error))

    tk.Button(root, text="Select MIDI file and create .ixp", width=32, height=2,
              font=("Segoe UI", 10, "bold"), bg="#3b82f6", fg="white",
              activebackground="#2563eb", activeforeground="white",
              relief="flat", cursor="hand2",
              command=run).pack(pady=(0, 8))
    tk.Button(root, text="Quit", width=32,
              font=("Segoe UI", 9), bg="#cbd5e1",
              relief="flat", cursor="hand2",
              command=root.destroy).pack(pady=(0, 16))

    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    x = (root.winfo_screenwidth() // 2) - (w // 2)
    y = (root.winfo_screenheight() // 2) - (h // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")

    root.mainloop()

if __name__ == "__main__":
    main()
