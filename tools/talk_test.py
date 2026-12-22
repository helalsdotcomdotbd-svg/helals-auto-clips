"""Dry run of the teacher's-own-video editor on one file in Drive "HELAL Auto Clips/Talk_Test" (no Telegram, no
posting, bot state untouched). Results (videos, plan, quote card) are saved as a GitHub Actions artifact."""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
from common import CFG, WORK, log  # noqa: E402

OUT = Path("talk_test_out")
OUT.mkdir(exist_ok=True)


def caption_check(limit=2):
    """Student videos already made: hear them again with the present method and count how many subtitles were
    different (numbers only: logs are public, so never what a student says). Started when .talk_test_trigger
    begins with "captions"."""
    import run, talking, talk_ai
    import talk_render as tr
    from drive import Drive
    drive = Drive()
    run.use_drive_gemini_key(drive)
    _, state = drive.read_state()
    clips = [c for _, c in sorted(state["clips"].items()) if c["seg"].get("student_video") and c.get("talk_prep_id")
             and (c["seg"].get("talk") or {}).get("words")]
    log(f"{len(clips)} student videos: " + ", ".join(c["status"] for c in clips))
    for n, c in enumerate(clips[:limit], 1):
        t = c["seg"]["talk"]
        prep = drive.download(c["talk_prep_id"], WORK / "cap_prep.mp4")
        voice = talking._voice_from_prep(prep, WORK / "cap_voice.wav")
        chunks = t["chunks"]
        paths = tr.chunk_audio(voice, chunks, WORK / "cap_chunks")
        full = tr.chunk_audio(voice, [[0.0, chunks[-1][1]]], WORK / "cap_full")[0]
        words = talk_ai.hear_student(chunks, paths, full, {})
        plan = talk_ai.exact_captions(json.loads(json.dumps(t["plan"])), words)
        drop = set(plan.get("drop", []))
        new = {x["i"]: talk_ai._plain(x["text"]) for x in plan["captions"] if x["i"] not in drop}
        old = {x["i"]: talk_ai._plain(x["text"]) for x in t["plan"]["captions"] if x["i"] not in drop}
        heard = {int(i): talk_ai._plain(w["text"]) for i, w in t["words"].items()}
        both = sorted(set(new) | set(old))
        from difflib import SequenceMatcher as SM
        like = lambda x, y: SM(None, " ".join(x), " ".join(y)).ratio()
        off = {d: sum(like(old.get(i, []), new.get(i + d, [])) > 0.8 for i in both) for d in range(-4, 5)}
        joined = lambda m: [w for i in both for w in m.get(i, [])]
        log(f"video {n}: whole text old/new alike {like(joined(old), joined(new)):.2f}; pieces alike by shift {off}")
        # the referee: a few differing pieces, each heard completely alone, no other piece in the request
        pick = [i for i in both if new.get(i) != old.get(i)]
        pick = pick[::max(1, len(pick) // 8)][:8]
        score = []
        for i in pick:
            from google.genai import types
            r = talk_ai._generate([talk_ai.STUDENT_TRANSCRIBE, f"Piece {i}:", types.Part.from_bytes(
                data=paths[i].read_bytes(), mime_type="audio/mp3")], talk_ai.Transcript, 0.1, "gemini-flash-lite-latest")
            alone = talk_ai._plain(" ".join(x["text"] for x in r["pieces"]))
            score.append((round(like(old.get(i, []), alone), 2), round(like(new.get(i, []), alone), 2)))
        log(f"video {n}: heard alone, likeness of (old, new): {score}")
        log(f"video {n}: {len(chunks)} pieces, {len(both)} subtitles; old subtitle not as heard now: "
            f"{sum(new.get(i) != old.get(i) for i in both)}; old listening different: "
            f"{sum(new.get(i) != heard.get(i) for i in both)}; rewritten by the plan step: "
            f"{sum(old.get(i, []) != heard.get(i, []) for i in both)}; words of the neighbour piece: "
            f"{sum(bool(old.get(i)) and old.get(i) != new.get(i) and old.get(i) in (new.get(i - 1), new.get(i + 1)) for i in both)}")


def main():
    trigger = Path(__file__).resolve().parent.parent / ".talk_test_trigger"
    if trigger.exists() and trigger.read_text().startswith("captions"):
        return caption_check()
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
