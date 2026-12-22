"""Bir martalik eksport: Firestore -> stt_import.json.gz (botning o'ziga kerak emas).

    pip install firebase-admin
    python tools/export_firebase.py service-account.json
"""
import gzip
import json
import sys

import firebase_admin
from firebase_admin import credentials, firestore


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    firebase_admin.initialize_app(credentials.Certificate(sys.argv[1]))
    db = firestore.client()

    def collection(name):
        return {d.id: d.to_dict() for d in db.collection(name).stream()}

    audio = collection("audio_index")
    for record in audio.values():
        record["user_ids"] = [record["user_id"]] if record.get("user_id") else []
    users = collection("users")
    for uid, user in users.items():
        user.setdefault("id", uid)
    data = {
        "schema_version": 1,
        "users": users,
        "stats": db.collection("settings").document("stats").get().to_dict() or {},
        "daily_stats": collection("daily_stats"),
        "audio_index": audio,
    }
    with gzip.open("stt_import.json.gz", "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)
    print(f"Tayyor: stt_import.json.gz — {len(users)} user, {len(audio)} audio")


if __name__ == "__main__":
    main()
