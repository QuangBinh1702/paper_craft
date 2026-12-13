"""VieNeu-TTS in its own process (so a job can be cancelled and the web server never holds the model).

    python tts_worker.py spec.json
spec = {"voice": "<voice id or empty>", "items": [{"text": "...", "out": "x.wav"}], "voices_out": "voices.json"}

Each item is read one sentence at a time and joined with a short breath, so the exact start and end of every sentence
is known: `x.wav.json` holds {"cues": [{"text", "start", "end"}], "dur"} and the subtitles are timed from it.
Prints `PROGRESS i n` after each item.
"""
import json, re, sys

GAP = 0.20          # the breath between two sentences, seconds
GAP_SOFT = 0.12     # after a sentence that ends in a comma-like break


def sentences(text):
    """Sentences as a narrator would breathe them; a very short tail joins the sentence before it."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+|(?<=[.!?…][”\"’»)])\s+|\n+", text.strip()) if p.strip()]
    out = []
    for p in parts:
        if out and len(p.split()) < 2 and len(out[-1]) < 120:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def trim(a, np, sr, keep=0.03):
    """Drop the model's leading and trailing silence so the joins are ours to time."""
    if a.size == 0:
        return a
    peak = float(np.max(np.abs(a))) or 1.0
    loud = np.nonzero(np.abs(a) > peak * 0.012)[0]
    if loud.size == 0:
        return a
    k = int(keep * sr)
    return a[max(0, loud[0] - k): min(a.size, loud[-1] + k)]


def main():
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    print("Đang nạp VieNeu-TTS (lần đầu sẽ tải mô hình về máy)...", flush=True)
    import numpy as np
    from vieneu import Vieneu
    tts = Vieneu()
    sr = int(getattr(tts, "sample_rate", 24000))
    voices = []
    try:
        voices = [dict(label=str(a), id=str(b)) for a, b in tts.list_preset_voices()]
    except Exception as e:   # the voice list is a nicety; synthesis still works with the default voice
        print("Không đọc được danh sách giọng:", e, flush=True)
    if spec.get("voices_out") and voices:
        json.dump(voices, open(spec["voices_out"], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    ids = {v["id"] for v in voices}
    voice = spec.get("voice") or None
    if voice and ids and voice not in ids:
        print(f"Không có giọng «{voice}», dùng giọng mặc định.", flush=True)
        voice = None
    items = spec.get("items", [])
    for i, it in enumerate(items):
        pieces, cues, t = [], [], 0.0
        sents = sentences(it["text"]) or [it["text"]]
        for k, sent in enumerate(sents):
            a = tts.infer(sent, voice=voice) if voice else tts.infer(sent)
            a = trim(np.asarray(a, dtype=np.float32).reshape(-1), np, sr)
            cues.append(dict(text=sent, start=round(t, 3), end=round(t + a.size / sr, 3)))
            pieces.append(a)
            t += a.size / sr
            if k < len(sents) - 1:
                gap = GAP if re.search(r"[.!?…][”\"’»)]*$", sent) else GAP_SOFT
                pieces.append(np.zeros(int(gap * sr), dtype=np.float32))
                t += int(gap * sr) / sr
        audio = np.concatenate(pieces) if pieces else np.zeros(int(0.3 * sr), dtype=np.float32)
        tts.save(audio, it["out"])
        json.dump(dict(cues=cues, dur=round(audio.size / sr, 3)), open(it["out"] + ".json", "w", encoding="utf-8"), ensure_ascii=False)
        print(f"PROGRESS {i + 1} {len(items)}", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
