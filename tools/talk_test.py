"""Dry run of the teacher's-own-video editor on one file in Drive "HELAL Auto Clips/Talk_Test" (no Telegram, no
posting, bot state untouched). Results (videos, plan, quote card) are saved as a GitHub Actions artifact."""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
from common import CFG, WORK, log  # noqa: E402

OUT = Path("talk_test_out")
OUT.mkdir(exist_ok=True)


def main():
    import run, talking, talk_ai, analyze, insights
    import talk_render as tr
    from drive import Drive
    CFG["drive_talk_test"] = "Talk_Test"
    drive = Drive()
    drive.ids["drive_talk_test"] = drive._folder("Talk_Test", drive.root)
    run.use_drive_gemini_key(drive)
    _, state = drive.read_state()
    run.STATE = state
    run.gemini_health(drive, state, force=True)
    analyze.LEARNED = insights.editor_notes(state)
    files = drive.list("drive_talk_test", video_only=True)
    name = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    files = [f for f in files if not name or f["name"] == name]
    if not files:
        log("no test video in Drive Talk_Test")
        return
    v = files[-1]
    t0 = time.time()
    src = drive.download(v["id"], WORK / ("src" + Path(v["name"]).suffix))
    log(f"downloaded {v['name']} in {time.time() - t0:.0f} s")
    voice, prep = WORK / "voice.wav", WORK / "prep.mp4"
    t = time.time(); tr.clean_voice(src, voice); log(f"voice {time.time() - t:.0f} s")
    t = time.time(); tr.prepare(src, voice, prep); log(f"prepare {time.time() - t:.0f} s")
    chunks = tr.speech_chunks(voice)
    paths = tr.chunk_audio(voice, chunks, WORK / "chunks")
    t = time.time(); words = talk_ai.transcribe(chunks, paths); log(f"transcribe {time.time() - t:.0f} s")
    t = time.time(); plan = talk_ai.make_plan(chunks, words, analyze.LEARNED); log(f"plan {time.time() - t:.0f} s")
    json.dump({"chunks": chunks, "words": words, "plan": plan}, open(OUT / "plan.json", "w"), ensure_ascii=False,
              indent=1)
    parts = [None] + [h for h in plan.get("highlights", [])[:3] if 0 <= h["first"] < h["last"] < len(chunks)]
    for n, part in enumerate(parts):
        seg = talking._seg_from_plan(plan, part)
        seg["talk"] = {"chunks": chunks, "words": {str(k): w for k, w in words.items()},
                       "plan": json.loads(json.dumps(plan)), "part": part}
        c = {"seg": seg, "source_name": v["name"]}
        out = OUT / f"part{n}.mp4"
        t = time.time()
        talking.render_clip(drive, c, prep, voice, out)
        log(f"render part {n}: {seg['end_s']:.0f} s video in {time.time() - t:.0f} s")
        note = talking.review(drive, c, prep, voice, out)
        log(f"review: {note}")
        json.dump({k: v_ for k, v_ in seg.items() if k != "talk"}, open(OUT / f"part{n}.json", "w"),
                  ensure_ascii=False, indent=1)
    if plan.get("quote_bn"):
        tr.quote_card(plan["quote_bn"], OUT / "quote.jpg")
    log(f"done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
