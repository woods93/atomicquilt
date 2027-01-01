// Atomic Quilt curation Worker. Custom domain: admin.atomicquilt.com (whole host behind Cloudflare Access).
// /api/* is handled here; everything else is the public site's admin page and data files, fetched from atomicquilt.com.
// Secrets/vars to set in the Worker settings:
//   GITHUB_TOKEN  (secret)  fine-grained token, repo woods93/atomicquilt, Contents: read and write
//   TEAM_DOMAIN   (var)     e.g. yourteam.cloudflareaccess.com
//   ACCESS_AUD    (var)     the Access application's AUD tag
//   PEOPLE        (var)     JSON: {"email@x.com":{"name":"Steve","role":"admin"}, "<service token client id>.access":{"name":"Ellis","role":"editor"}}
const REPO = "woods93/atomicquilt", BRANCH = "main";
const CATS = ["now", "cleanup", "history", "workers", "research"];
const J = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: { "Content-Type": "application/json" } });
const b64u = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));

async function who(req, env) {
  const jwt = req.headers.get("Cf-Access-Jwt-Assertion");
  if (!jwt) return null;
  const [h, p, s] = jwt.split(".");
  const head = JSON.parse(new TextDecoder().decode(b64u(h))), pay = JSON.parse(new TextDecoder().decode(b64u(p)));
  const keys = (await (await fetch(`https://${env.TEAM_DOMAIN}/cdn-cgi/access/certs`, { cf: { cacheTtl: 3600 } })).json()).keys;
  const k = keys.find(x => x.kid === head.kid); if (!k) return null;
  const key = await crypto.subtle.importKey("jwk", k, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64u(s), new TextEncoder().encode(h + "." + p));
  const aud = [].concat(pay.aud || []);
  if (!ok || pay.exp * 1000 < Date.now() || !aud.includes(env.ACCESS_AUD)) return null;
  const id = (pay.email || pay.common_name || "").toLowerCase();
  const people = JSON.parse(env.PEOPLE || "{}");
  const key2 = Object.keys(people).find(x => x.toLowerCase() === id || id.startsWith(x.toLowerCase().replace(/\.access$/, "")));
  return key2 ? people[key2] : null;
}

const gh = (env, path, init = {}) => fetch(`https://api.github.com/repos/${REPO}${path}`, {
  ...init, headers: { Authorization: `Bearer ${env.GITHUB_TOKEN}`, "User-Agent": "atomicquilt-curation", Accept: "application/vnd.github+json", ...(init.headers || {}) } });

async function readFile(env, name) {
  const r = await gh(env, `/contents/data/${name}?ref=${BRANCH}`);
  if (!r.ok) throw new Error(`read ${name}: ${r.status}`);
  const j = await r.json();
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(j.content.replace(/\n/g, "")), c => c.charCodeAt(0))));
}

export function applyDecisions(dec, cands, stories, dism, who, today) {
  const byId = Object.fromEntries((cands.items || []).filter(c => c.id).map(c => [c.id, c]));
  const log = []; let nid = Math.max(0, ...stories.items.map(s => /^s\d+$/.test(s.id || "") ? +s.id.slice(1) : 0));
  const done = new Set();
  for (const p of dec.publish || []) {
    const c = byId[p.id];
    if (!c || !CATS.includes(p.cat) || !String(p.blurb || "").trim()) { log.push("skipped " + p.id); continue; }
    done.add(p.id);
    if (stories.items.some(s => s.url === c.url)) continue;
    nid++;
    const e = { cat: p.cat, title: String(p.title || c.title).slice(0, 300), url: c.url, src: c.src, date: c.date || today,
      blurb: String(p.blurb).trim().slice(0, 1200), id: "s" + String(nid).padStart(3, "0"), published_by: who, published_at: today };
    if (p.big) e.big = 1;
    if (/^https:\/\/[^\s"'<>]{4,500}$/.test(String(p.img || "").trim())) { e.img = String(p.img).trim(); if (String(p.credit || "").trim()) e.credit = String(p.credit).trim().slice(0, 200); }
    stories.items.unshift(e); log.push("published " + e.id);
  }
  for (const id of dec.dismiss || []) { const c = byId[id]; if (c) { done.add(id); if (!dism.includes(c.url)) dism.push(c.url); log.push("dismissed " + id); } }
  for (const id of dec.unpublish || []) { const n = stories.items.length; stories.items = stories.items.filter(s => s.id !== id); if (stories.items.length < n) log.push("unpublished " + id); }
  cands.items = (cands.items || []).filter(c => !done.has(c.id));
  stories.updated = today;
  return log;
}

async function commit(env, files, message, who) {
  const ref = await (await gh(env, `/git/ref/heads/${BRANCH}`)).json(); const base = ref.object.sha;
  const bc = await (await gh(env, `/git/commits/${base}`)).json();
  const tree = await (await gh(env, `/git/trees`, { method: "POST", body: JSON.stringify({ base_tree: bc.tree.sha,
    tree: Object.entries(files).map(([path, content]) => ({ path, mode: "100644", type: "blob", content })) }) })).json();
  const nc = await (await gh(env, `/git/commits`, { method: "POST", body: JSON.stringify({ message, tree: tree.sha, parents: [base],
    author: { name: who, email: "actions@users.noreply.github.com" } }) })).json();
  const up = await gh(env, `/git/refs/heads/${BRANCH}`, { method: "PATCH", body: JSON.stringify({ sha: nc.sha }) });
  if (!up.ok) throw new Error("push failed " + up.status);
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    const me = await who(req, env).catch(() => null);
    if (!me) return J({ error: "not signed in" }, 401);
    if (u.pathname === "/api/whoami") return J(me);
    if (u.pathname === "/api/decisions" && req.method === "POST") {
      const dec = await req.json();
      const [cands, stories, dism] = await Promise.all(["candidates.json", "stories.json", "dismissed.json"].map(n => readFile(env, n)));
      const log = applyDecisions(dec, cands, stories, dism, me.name, new Date().toISOString().slice(0, 10));
      await commit(env, {
        "data/candidates.json": JSON.stringify(cands, null, 1), "data/stories.json": JSON.stringify(stories, null, 1),
        "data/dismissed.json": JSON.stringify(dism, null, 1) }, `Curation by ${me.name}: ${log.join("; ").slice(0, 200)}`, me.name);
      return J({ ok: true, log });
    }
    if (u.pathname === "/api/testfeed" && req.method === "GET") {
      try {
        const t = new URL(u.searchParams.get("url") || ""); if (t.protocol !== "https:") throw new Error("https only");
        const r = await fetch(t, { headers: { "User-Agent": "Mozilla/5.0 (compatible; AtomicQuiltBot/1.0)" } });
        const x = await r.text();
        const items = [...x.matchAll(/<(item|entry)[\s>][\s\S]*?<\/\1>/g)].map(m => (m[0].match(/<title[^>]*>([\s\S]*?)<\/title>/) || [])[1] || "").map(v => v.replace(/<!\[CDATA\[|\]\]>/g, "").replace(/<[^>]+>/g, "").trim());
        return J({ ok: r.ok && items.length > 0, status: r.status, count: items.length, titles: items.slice(0, 3) });
      } catch (e) { return J({ ok: false, error: String(e.message || e) }); }
    }
    if (u.pathname === "/api/sources" && req.method === "POST") {
      const dec = await req.json(); const src = await readFile(env, "sources.json"); const log = [];
      for (const [id, on] of Object.entries(dec.toggle || {})) { const x = src.sources.find(v => v.id === id); if (x) { x.on = !!on; log.push((on ? "enabled " : "disabled ") + id); } }
      for (const id of dec.remove || []) { const n = src.sources.length; src.sources = src.sources.filter(v => v.id !== id); if (src.sources.length < n) log.push("removed " + id); }
      for (const a of dec.add || []) {
        const t = new URL(a.url); if (t.protocol !== "https:" || !String(a.name || "").trim()) { log.push("skipped add"); continue; }
        let id = String(a.name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "feed"; while (src.sources.some(v => v.id === id)) id += "-2";
        src.sources.push({ id, name: String(a.name).trim().slice(0, 80), type: "rss", url: a.url, label: t.hostname.replace(/^www\./, ""),
          filter: ["none", "loose", "strict", "atomic"].includes(a.filter) ? a.filter : "atomic", on: true });
        log.push("added " + id);
      }
      src.updated = new Date().toISOString().slice(0, 10);
      await commit(env, { "data/sources.json": JSON.stringify(src, null, 1) }, `Sources by ${me.name}: ${log.join("; ").slice(0, 200)}`, me.name);
      return J({ ok: true, log });
    }
    if (req.method === "GET" && !u.pathname.startsWith("/api/")) {
      const path = u.pathname === "/" ? "/admin.html" : u.pathname;
      if (path !== "/admin.html" && !/^\/(data|fonts|img)\//.test(path)) return J({ error: "not found" }, 404);
      const r = await fetch("https://atomicquilt.com" + path + "?v=" + Date.now(), { cf: { cacheTtl: 0 } });
      return new Response(r.body, { status: r.status, headers: { "Content-Type": r.headers.get("Content-Type") || "text/plain", "Cache-Control": "no-store" } });
    }
    return J({ error: "not found" }, 404);
  }
};
