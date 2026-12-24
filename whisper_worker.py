"""Whisper alohida jarayonda ishlaydi (faster-whisper, CTranslate2, CPU, int8).

Ish tugagach jarayon yopiladi va model egallagan xotira tizimga to'liq qaytadi.
Ishlatilishi: python whisper_worker.py <audio> <natija.json> <model>
"""
import json
import sys


def main(audio_path: str, out_path: str, model_name: str) -> None:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments_iter, info = model.transcribe(audio_path, word_timestamps=True, beam_size=1, vad_filter=True)
    segments = []
    for s in segments_iter:  # generator: har bir segment alohida o'qiladi
        segments.append({
            "start": round(float(s.start), 2),
            "end": round(float(s.end), 2),
            "text": str(s.text),
            "words": [{"w": str(w.word), "s": round(float(w.start), 2), "e": round(float(w.end), 2)}
                      for w in (s.words or [])],
        })
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"language": info.language, "segments": segments}, f, ensure_ascii=False)


if __name__ == "__main__":
    main(*sys.argv[1:4])
