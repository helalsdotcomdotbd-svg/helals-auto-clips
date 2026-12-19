// HELAL Clips — Telegram relay (Cloudflare Worker, free plan).
// Telegram sends every button press / message here instantly. The worker:
//   1. answers the button at once (so the teacher sees a reply in 1-2 seconds),
//   2. keeps the update in KV (binding name: Q) for the GitHub job to read,
//   3. starts the GitHub job right away (secret GH_TOKEN, fine-grained, Actions: read & write on the repo).
//   4. WATCHDOG (Cron Trigger "*/15 * * * *" on the worker): starts the job every 15 minutes when none is
//      running (so posting times are kept even when GitHub's own timer is late or skips), and tells the
//      teacher on Telegram when the GitHub jobs have stopped working (e.g. 2026-12-16..19: GitHub refused
//      every run for 2.5 days and nobody knew, because the bot itself runs on GitHub).
// Secrets on the worker: TELEGRAM_BOT_TOKEN, GH_TOKEN. KV binding: Q.
// The shared key is derived from the bot token, so no extra password is needed anywhere.

const REPO = "helalsdotcomdotbd-svg/helals-auto-clips";
const WORKFLOW = "clips.yml";

async function relayKey(token) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(token),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode("helal-relay"));
  return [...new Uint8Array(sig)].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 40);
}

async function tg(env, method, body) {
  return fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
}

const REPLIES = {
  ap: "✅ পেয়েছি! লাইনে রাখা হচ্ছে…",
  cx: "❌ পেয়েছি, বাদ দেওয়া হচ্ছে…",
  re: "✏️ পেয়েছি, এক মিনিটের মধ্যে প্রশ্ন আসছে…",
  mo: "➕ পেয়েছি, এক মিনিটের মধ্যে প্রশ্ন আসছে…",
};

function gh(env, path, init = {}) {
  return fetch(`https://api.github.com/repos/${REPO}${path}`, {
    ...init,
    headers: {
      "Authorization": `Bearer ${env.GH_TOKEN}`, "Accept": "application/vnd.github+json",
      "User-Agent": "helal-clips-relay", "X-GitHub-Api-Version": "2022-11-28",
    },
  });
}

async function startJob(env, update) {
  if (!env.GH_TOKEN) return;
  await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${env.GH_TOKEN}`, "Accept": "application/vnd.github+json",
      "User-Agent": "helal-clips-relay", "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify({ ref: "main", inputs: { update: JSON.stringify(update).slice(0, 60000) } }),
  });
}

async function handle(env, u) {
  const chat = (u.message && u.message.chat && u.message.chat.id) ||
    (u.callback_query && u.callback_query.message && u.callback_query.message.chat.id);
  if (chat) await env.Q.put("chat", String(chat));  // the watchdog writes here when something breaks
  const cb = u.callback_query;
  if (cb) {
    const action = (cb.data || "").split(":")[0];
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: REPLIES[action] || "পেয়েছি" });
  }
  await startJob(env, u);
}

// ---------- watchdog ----------
const HOUR = 3600 * 1000;

async function warn(env, kind, text, everyHours) {
  const chat = await env.Q.get("chat");
  if (!chat) return;
  const last = parseInt((await env.Q.get("warn:" + kind)) || "0", 10);
  if (Date.now() - last < everyHours * HOUR) return;
  await env.Q.put("warn:" + kind, String(Date.now()));
  await tg(env, "sendMessage", { chat_id: chat, text, parse_mode: "HTML" });
}

async function watchdog(env) {
  if (!env.GH_TOKEN) return;
  const r = await gh(env, `/actions/workflows/${WORKFLOW}/runs?per_page=20`);
  if (!r.ok) {
    await warn(env, "gh_api", "⚠️ পাহারাদার GitHub-এ ঢুকতে পারছে না (" + r.status + ")। ভিডিও পোস্ট থেমে থাকতে পারে। Claude-কে জানান।", 12);
    return;
  }
  const runs = (await r.json()).workflow_runs || [];
  const running = runs.some(x => x.status === "in_progress" || x.status === "queued" || x.status === "waiting");
  const lastOk = runs.find(x => x.conclusion === "success");
  const okAge = lastOk ? Date.now() - Date.parse(lastOk.updated_at) : Infinity;
  const failed = runs.slice(0, 3).filter(x => x.conclusion === "failure").length;
  if (okAge > 3 * HOUR && !running && (failed >= 2 || runs.length === 0 || okAge > 6 * HOUR)) {
    const h = okAge === Infinity ? "অনেকক্ষণ" : Math.floor(okAge / HOUR) + " ঘণ্টা";
    await warn(env, "stopped",
      "🚨 ভিডিওর সিস্টেম " + h + " ধরে কাজ করছে না (GitHub কাজ চালাতে দিচ্ছে না)। এই সময়ে কোনো ভিডিও পোস্ট হচ্ছে না।\n\n" +
      "Claude-কে এই মেসেজটা জানান, ঠিক করে দেবে।", 6);
    await env.Q.put("was_down", "1");
  } else if (okAge < HOUR && (await env.Q.get("was_down"))) {
    await env.Q.delete("was_down");
    await env.Q.delete("warn:stopped");
    await warn(env, "back", "✅ ভিডিওর সিস্টেম আবার ঠিকমতো চলছে।", 1);
  }
  // keep the posting times: start a job when none is running (each quick check costs ~1 minute, free on a
  // public repository); the job itself decides whether a posting time has come
  if (!running) await startJob(env, { kick: "watchdog" });
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(watchdog(env));
  },

  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    if (!env.TELEGRAM_BOT_TOKEN) return new Response("HELAL relay: TELEGRAM_BOT_TOKEN secret missing", { status: 500 });
    const key = await relayKey(env.TELEGRAM_BOT_TOKEN);

    if (req.method === "POST" && url.pathname === "/tg") {
      if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== key) return new Response("forbidden", { status: 403 });
      const u = await req.json();
      await env.Q.put("u:" + String(u.update_id).padStart(12, "0"), JSON.stringify(u), { expirationTtl: 14 * 86400 });
      ctx.waitUntil(handle(env, u));
      return new Response("ok");
    }

    if (url.pathname === "/updates") {
      if (req.headers.get("X-Key") !== key) return new Response("forbidden", { status: 403 });
      const offset = parseInt(url.searchParams.get("offset") || "0", 10);
      const out = [];
      let cursor;
      do {
        const page = await env.Q.list({ prefix: "u:", cursor });
        for (const k of page.keys) {
          const id = parseInt(k.name.slice(2), 10);
          if (id < offset) { ctx.waitUntil(env.Q.delete(k.name)); continue; }
          const v = await env.Q.get(k.name);
          if (v) out.push(JSON.parse(v));
        }
        cursor = page.list_complete ? undefined : page.cursor;
      } while (cursor);
      out.sort((a, b) => a.update_id - b.update_id);
      return Response.json({ ok: true, result: out });
    }

    return new Response("HELAL relay is running. KV: " + (env.Q ? "ok" : "missing") +
      " · GitHub: " + (env.GH_TOKEN ? "ok" : "missing"));
  },
};
