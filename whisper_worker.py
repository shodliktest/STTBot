"""Whisper alohida jarayonda ishlaydi: ish tugagach jarayon yopiladi va
torch hamda model egallagan xotira tizimga to'liq qaytadi.

Ishlatilishi: python whisper_worker.py <audio> <natija.json> <model>
"""
import json
import sys


def main(audio_path: str, out_path: str, model_name: str) -> None:
    import whisper

    model = whisper.load_model(model_name)
    result = model.transcribe(audio_path, fp16=False, word_timestamps=True)
    segments = [
        {"start": float(s.get("start", 0)), "end": float(s.get("end", 0)), "text": str(s.get("text", "")),
         "words": [{"w": str(w.get("word", "")), "s": round(float(w.get("start", 0)), 2),
                    "e": round(float(w.get("end", 0)), 2)} for w in s.get("words", [])]}
        for s in result.get("segments", [])
    ]
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"language": result.get("language"), "segments": segments}, f, ensure_ascii=False)


if __name__ == "__main__":
    main(*sys.argv[1:4])
