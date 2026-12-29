/**
 * EloForge Cloudflare Worker — Backend seguro de producción
 * - Endpoints cerrados de negocio (cero proxy abierto a Riot API)
 * - Caché D1: 21 días para Match-V5 y Timeline inmutables por matchId, 8 min para perfiles, 30 min para scouting
 * - Secretos aislados en env (RIOT_API_KEY, GEMINI_API_KEY, DISCORD_WEBHOOK_URL, CLIENT_APP_TOKEN opcional)
 */

const PLATFORM_HOSTS = {
  LAS: "la2.api.riotgames.com",
  LAN: "la1.api.riotgames.com",
  NA: "na1.api.riotgames.com",
  BR: "br1.api.riotgames.com",
  EUW: "euw1.api.riotgames.com",
  EUNE: "eun1.api.riotgames.com",
  KR: "kr.api.riotgames.com",
  JP: "jp1.api.riotgames.com",
  OCE: "oc1.api.riotgames.com",
};

const REGIONAL_HOSTS = {
  LAS: "americas.api.riotgames.com",
  LAN: "americas.api.riotgames.com",
  NA: "americas.api.riotgames.com",
  BR: "americas.api.riotgames.com",
  EUW: "europe.api.riotgames.com",
  EUNE: "europe.api.riotgames.com",
  KR: "asia.api.riotgames.com",
  JP: "asia.api.riotgames.com",
  OCE: "sea.api.riotgames.com",
};

const TIER_ES = {
  IRON: "Hierro",
  BRONZE: "Bronce",
  SILVER: "Plata",
  GOLD: "Oro",
  PLATINUM: "Platino",
  EMERALD: "Esmeralda",
  DIAMOND: "Diamante",
  MASTER: "Maestro",
  GRANDMASTER: "Gran Maestro",
  CHALLENGER: "Retador",
};

const ALLOWED_FEEDBACK_CATS = new Set(["bug", "recomendacion", "idea", "general"]);

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

function getClientIp(request) {
  return request.headers.get("CF-Connecting-IP") || request.headers.get("X-Forwarded-For") || "unknown";
}

function checkClientHeader(request, env) {
  const expected = (env.CLIENT_APP_TOKEN || "").trim();
  if (!expected) return true;
  return (request.headers.get("X-EloForge-Client") || "").trim() === expected;
}

function parseRiotId(raw) {
  const s = String(raw || "").trim();
  const idx = s.indexOf("#");
  if (idx <= 0 || idx === s.length - 1 || s.length > 48) return null;
  const gameName = s.slice(0, idx).trim();
  const tagLine = s.slice(idx + 1).trim();
  if (!gameName || !tagLine || gameName.length > 24 || tagLine.length > 10) return null;
  return { gameName, tagLine, full: `${gameName}#${tagLine}` };
}

async function checkRateLimit(env, bucketKey, maxHits, windowSec) {
  const now = Math.floor(Date.now() / 1000);
  const row = await env.DB.prepare("SELECT hits, reset_at FROM rate_limits WHERE bucket_key = ?")
    .bind(bucketKey)
    .first();
  if (!row || row.reset_at <= now) {
    await env.DB.prepare(
      "INSERT INTO rate_limits (bucket_key, hits, reset_at) VALUES (?, 1, ?) ON CONFLICT(bucket_key) DO UPDATE SET hits = 1, reset_at = excluded.reset_at"
    )
      .bind(bucketKey, now + windowSec)
      .run();
    return { ok: true, remaining: maxHits - 1 };
  }
  if (row.hits >= maxHits) {
    return { ok: false, retryAfter: Math.max(1, row.reset_at - now) };
  }
  await env.DB.prepare("UPDATE rate_limits SET hits = hits + 1 WHERE bucket_key = ?")
    .bind(bucketKey)
    .run();
  return { ok: true, remaining: maxHits - row.hits - 1 };
}

async function riotGet(url, apiKey, retries = 1) {
  for (let attempt = 0; attempt <= retries; attempt++) {
    const resp = await fetch(url, {
      headers: { "X-Riot-Token": apiKey, Accept: "application/json" },
    });
    if (resp.status === 429 && attempt < retries) {
      const ra = Number(resp.headers.get("Retry-After") || 1);
      const waitMs = Math.min(2500, Math.max(500, Math.round(ra * 1000)));
      await new Promise((r) => setTimeout(r, waitMs));
      continue;
    }
    if (resp.status !== 200) return { status: resp.status, data: null };
    return { status: 200, data: await resp.json() };
  }
  return { status: 429, data: null };
}

function fmtLeagueEntry(ent) {
  const tierRaw = String(ent.tier || "").toUpperCase();
  const tierEs = TIER_ES[tierRaw] || tierRaw;
  const div = String(ent.rank || "").trim();
  const lp = Number(ent.leaguePoints || 0);
  const w = Number(ent.wins || 0);
  const l = Number(ent.losses || 0);
  const tot = w + l;
  const wr = tot > 0 ? Math.round((w / tot) * 1000) / 10 : 0;
  return {
    label: `${tierEs} ${div} (${lp} LP)`.trim(),
    record: `${w}V ${l}D (${wr}%)`,
    tier: tierRaw.toLowerCase(),
    wr: Math.round(wr),
    games: tot,
  };
}

async function getCachedMatch(env, regHost, matchId, ttlSec) {
  const now = Math.floor(Date.now() / 1000);
  const cached = await env.DB.prepare("SELECT payload_json, cached_at FROM match_cache WHERE match_id = ?")
    .bind(matchId)
    .first();
  if (cached && now - cached.cached_at < ttlSec) {
    try {
      const parsed = JSON.parse(cached.payload_json);
      const p0 = parsed?.info?.participants?.[0];
      if (
        parsed?.info?.gameEndTimestamp &&
        Array.isArray(parsed?.info?.teams) &&
        p0 &&
        "item6" in p0 &&
        "champLevel" in p0 &&
        "summoner1Id" in p0
      ) {
        return parsed;
      }
    } catch (_) {}
  }
  const { status, data } = await riotGet(
    `https://${regHost}/lol/match/v5/matches/${encodeURIComponent(matchId)}`,
    env.RIOT_API_KEY
  );
  if (status !== 200 || !data || !data.info) return null;

  // Guardar solo el subconjunto compacto necesario (ahorra espacio en D1 y ancho de banda)
  const compact = {
    metadata: { matchId },
    info: {
      gameCreation: data.info.gameCreation || 0,
      gameEndTimestamp: data.info.gameEndTimestamp || 0,
      gameDuration: data.info.gameDuration || 0,
      queueId: data.info.queueId || 0,
      teams: (data.info.teams || []).map((t) => ({
        teamId: t.teamId,
        win: Boolean(t.win),
        baron: t.objectives?.baron?.kills || 0,
        dragon: t.objectives?.dragon?.kills || 0,
        tower: t.objectives?.tower?.kills || 0,
        horde: t.objectives?.horde?.kills || 0,
        riftHerald: t.objectives?.riftHerald?.kills || 0,
      })),
      participants: (data.info.participants || []).map((p) => ({
        puuid: p.puuid,
        participantId: p.participantId,
        teamId: p.teamId,
        championName: p.championName,
        champLevel: p.champLevel || 1,
        summoner1Id: p.summoner1Id || 0,
        summoner2Id: p.summoner2Id || 0,
        keystoneId: p.perks?.styles?.[0]?.selections?.[0]?.perk || 0,
        subStyleId: p.perks?.styles?.[1]?.style || 0,
        teamPosition: p.teamPosition,
        individualPosition: p.individualPosition,
        riotIdGameName: p.riotIdGameName,
        riotIdTagline: p.riotIdTagline,
        summonerName: p.summonerName,
        profileIcon: p.profileIcon,
        win: Boolean(p.win),
        kills: p.kills || 0,
        deaths: p.deaths || 0,
        assists: p.assists || 0,
        totalMinionsKilled: p.totalMinionsKilled || 0,
        neutralMinionsKilled: p.neutralMinionsKilled || 0,
        visionWardsBoughtInGame: p.visionWardsBoughtInGame || 0,
        visionScore: p.visionScore || 0,
        totalDamageDealtToChampions: p.totalDamageDealtToChampions || 0,
        damageDealtToTurrets: p.damageDealtToTurrets || 0,
        goldEarned: p.goldEarned || 0,
        item0: p.item0 || 0,
        item1: p.item1 || 0,
        item2: p.item2 || 0,
        item3: p.item3 || 0,
        item4: p.item4 || 0,
        item5: p.item5 || 0,
        item6: p.item6 || 0,
        roleBoundItem: p.roleBoundItem || 0,
        challenges: {
          laneMinionsFirst10Minutes: p.challenges?.laneMinionsFirst10Minutes ?? null,
          jungleCsBefore10Minutes: p.challenges?.jungleCsBefore10Minutes ?? null,
          turretPlatesTaken: p.challenges?.turretPlatesTaken ?? 0,
          soloKills: p.challenges?.soloKills ?? 0,
        },
      })),
    },
  };
  await env.DB.prepare(
    "INSERT INTO match_cache (match_id, payload_json, cached_at) VALUES (?, ?, ?) ON CONFLICT(match_id) DO UPDATE SET payload_json = excluded.payload_json, cached_at = excluded.cached_at"
  )
    .bind(matchId, JSON.stringify(compact), now)
    .run();
  return compact;
}

async function getCachedTimelineSummary(env, regHost, matchId, ttlSec) {
  const now = Math.floor(Date.now() / 1000);
  const cached = await env.DB.prepare("SELECT summary_json, cached_at FROM timeline_cache WHERE match_id = ?")
    .bind(matchId)
    .first();
  let staleCached = null;
  if (cached && now - cached.cached_at < ttlSec) {
    try {
      const parsed = JSON.parse(cached.summary_json);
      if (parsed && parsed.eventsByPid) return parsed;
      // Registro D1 previo sin coordenadas (x,y): conservar como fallback mientras refrescamos suavemente
      staleCached = parsed;
    } catch (_) {}
  }
  const { status, data } = await riotGet(
    `https://${regHost}/lol/match/v5/matches/${encodeURIComponent(matchId)}/timeline`,
    env.RIOT_API_KEY
  );
  if (status !== 200 || !data?.info?.frames) return staleCached;

  const frames = data.info.frames;
  const gold15 = {};
  if (frames.length > 15 && frames[15].participantFrames) {
    for (const [pid, pf] of Object.entries(frames[15].participantFrames)) {
      if (pf && typeof pf.totalGold === "number") gold15[pid] = pf.totalGold;
    }
  }
  const deathsByPid = {};
  const eventsByPid = {};
  const ensureEv = (pidKey) => {
    if (!eventsByPid[pidKey]) eventsByPid[pidKey] = { d: [], k: [] };
    return eventsByPid[pidKey];
  };
  for (const fr of frames) {
    for (const ev of fr.events || []) {
      if (ev.type === "CHAMPION_KILL" && ev.victimId) {
        const key = String(ev.victimId);
        if (!deathsByPid[key]) deathsByPid[key] = { early: 0, mid: 0, late25: 0, late: 0, solo: 0 };
        const ts = Number(ev.timestamp || 0);
        let phase = "late";
        if (ts < 840000) {
          deathsByPid[key].early += 1;
          phase = "early";
        } else {
          deathsByPid[key].late += 1;
          if (ts < 1500000) {
            deathsByPid[key].mid += 1;
            phase = "mid";
          } else {
            deathsByPid[key].late25 += 1;
            phase = "late";
          }
        }
        if (!ev.assistingParticipantIds || ev.assistingParticipantIds.length === 0) {
          deathsByPid[key].solo += 1;
        }
        const pos = ev.position;
        if (pos && typeof pos.x === "number" && typeof pos.y === "number") {
          const sec = Math.max(0, Math.round(ts / 1000));
          const px = Math.round(pos.x);
          const py = Math.round(pos.y);
          const killerId = Number(ev.killerId || 0);
          ensureEv(key).d.push({ x: px, y: py, s: sec, p: phase, o: killerId });
          if (killerId > 0) {
            ensureEv(String(killerId)).k.push({ x: px, y: py, s: sec, p: phase, o: Number(ev.victimId) });
          }
        }
      }
    }
  }
  const durationMin = Math.max(0, frames.length - 1);
  const summary = { gold15, deathsByPid, eventsByPid, durationMin };
  await env.DB.prepare(
    "INSERT INTO timeline_cache (match_id, summary_json, cached_at) VALUES (?, ?, ?) ON CONFLICT(match_id) DO UPDATE SET summary_json = excluded.summary_json, cached_at = excluded.cached_at"
  )
    .bind(matchId, JSON.stringify(summary), now)
    .run();
  return summary;
}

async function handleProfile(request, env, url) {
  if (!env.RIOT_API_KEY) return jsonResp({ ok: false, error: "RIOT_API_KEY no configurada en Worker." }, 503);

  const ip = getClientIp(request);
  const rl = await checkRateLimit(env, `prof:${ip}`, 20, 600);
  if (!rl.ok) return jsonResp({ ok: false, error: "Demasiadas consultas seguidas. Intenta en unos minutos." }, 429);

  const parsed = parseRiotId(url.searchParams.get("riot_id"));
  if (!parsed) return jsonResp({ ok: false, error: "Formato inválido. Usa Nombre#TAG." }, 400);

  const region = String(url.searchParams.get("region") || "LAS").trim().toUpperCase();
  const platHost = PLATFORM_HOSTS[region];
  const regHost = REGIONAL_HOSTS[region];
  if (!platHost || !regHost) return jsonResp({ ok: false, error: "Región no soportada." }, 400);

  const queue = String(url.searchParams.get("queue") || "solo").trim().toLowerCase() === "flex" ? "flex" : "solo";
  const forceRefresh = url.searchParams.get("refresh") === "1";
  const now = Math.floor(Date.now() / 1000);
  const cacheKey = `${region}:${parsed.full.toLowerCase()}:${queue}`;
  const profTtl = Number(env.PROFILE_CACHE_TTL_SEC || 480);
  const matchTtl = Number(env.MATCH_CACHE_TTL_DAYS || 21) * 86400;

  const cachedProf = await env.DB.prepare("SELECT payload_json, expires_at FROM profile_cache WHERE cache_key = ?")
    .bind(cacheKey)
    .first();
  if (cachedProf && cachedProf.expires_at > now) {
    const cachedAge = now - (cachedProf.expires_at - profTtl);
    if (!forceRefresh || cachedAge < 20) {
      try {
        return jsonResp({ ...JSON.parse(cachedProf.payload_json), cached: true });
      } catch (_) {}
    }
  }

  // 1) Account-V1
  const accRes = await riotGet(
    `https://${regHost}/riot/account/v1/accounts/by-riot-id/${encodeURIComponent(parsed.gameName)}/${encodeURIComponent(parsed.tagLine)}`,
    env.RIOT_API_KEY
  );
  if (accRes.status === 401 || accRes.status === 403) {
    return jsonResp({ ok: false, error: "Clave Riot API en el servidor expiró o fue rechazada." }, 502);
  }
  if (accRes.status === 429) {
    return jsonResp(
      { ok: false, error: "⏳ Límite temporal de Riot API alcanzado; espera unos segundos y vuelve a intentar." },
      429
    );
  }
  if (accRes.status === 404) {
    return jsonResp({ ok: false, error: `No se encontró la cuenta ${parsed.full} (HTTP 404).` }, 404);
  }
  if (accRes.status !== 200 || !accRes.data?.puuid) {
    return jsonResp(
      { ok: false, error: `Error temporal de Riot API (HTTP ${accRes.status}); intenta en unos segundos.` },
      502
    );
  }
  const puuid = accRes.data.puuid;
  const canonicalId = `${accRes.data.gameName || parsed.gameName}#${accRes.data.tagLine || parsed.tagLine}`;

  // 2) Summoner-V4 + League-V4 en paralelo
  const [sumRes, lgRes] = await Promise.all([
    riotGet(`https://${platHost}/lol/summoner/v4/summoners/by-puuid/${puuid}`, env.RIOT_API_KEY),
    riotGet(`https://${platHost}/lol/league/v4/entries/by-puuid/${puuid}`, env.RIOT_API_KEY),
  ]);

  const entries = Array.isArray(lgRes.data) ? lgRes.data : [];
  const soloEnt = entries.find((e) => e.queueType === "RANKED_SOLO_5x5") || entries[0] || null;
  const flexEnt = entries.find((e) => e.queueType === "RANKED_FLEX_SR") || null;
  const soloFmt = soloEnt ? fmtLeagueEntry(soloEnt) : { label: "Sin clasificar", record: "Sin partidas Solo/Dúo" };
  const flexFmt = flexEnt ? fmtLeagueEntry(flexEnt) : null;

  // 3) Match-V5 IDs
  const qId = queue === "flex" ? 440 : 420;
  let queueLabel = queue === "flex" ? "Clasificatoria Flexible" : "Clasificatoria Solo/Dúo";
  let idsRes = await riotGet(
    `https://${regHost}/lol/match/v5/matches/by-puuid/${puuid}/ids?queue=${qId}&start=0&count=20`,
    env.RIOT_API_KEY
  );
  let matchIds = Array.isArray(idsRes.data) ? idsRes.data : [];
  if (matchIds.length < 3 && queue === "solo") {
    const fb = await riotGet(
      `https://${regHost}/lol/match/v5/matches/by-puuid/${puuid}/ids?start=0&count=20`,
      env.RIOT_API_KEY
    );
    if (Array.isArray(fb.data) && fb.data.length > matchIds.length) {
      matchIds = fb.data;
      queueLabel = "Partidas recientes";
    }
  }
  if (matchIds.length === 0) {
    return jsonResp({ ok: false, error: "No se encontraron partidas recientes en Riot API." }, 404);
  }

  // 4) Match-V5 (con caché D1 de 21 días por matchId) + Timeline compacto para las 8 más recientes
  const matches = [];
  for (let i = 0; i < matchIds.length; i += 4) {
    const chunk = matchIds.slice(i, i + 4);
    const resChunk = await Promise.all(chunk.map((mid) => getCachedMatch(env, regHost, mid, matchTtl)));
    for (const m of resChunk) if (m) matches.push(m);
  }

  // Detectar respuesta parcial por HTTP 429 / timeouts de Riot para NO envenenar profile_cache en D1
  const expectedMatches = matchIds.length;
  const fetchedMatches = matches.length;
  let validKpiMatches = 0;
  for (const m of matches) {
    const parts = m?.info?.participants;
    if (!Array.isArray(parts)) continue;
    const me = parts.find((p) => p && p.puuid === puuid);
    if (me && (Number(me.totalDamageDealtToChampions) > 0 || Number(me.goldEarned) > 0)) {
      validKpiMatches += 1;
    }
  }
  const isPartial =
    (expectedMatches >= 12 && fetchedMatches < 12) ||
    (expectedMatches > 0 && fetchedMatches < Math.ceil(expectedMatches * 0.65)) ||
    (fetchedMatches > 0 && validKpiMatches === 0);

  const timelines = {};
  const tlIds = matchIds.slice(0, 8);
  for (let i = 0; i < tlIds.length; i += 4) {
    const chunk = tlIds.slice(i, i + 4);
    const resChunk = await Promise.all(chunk.map((mid) => getCachedTimelineSummary(env, regHost, mid, matchTtl)));
    chunk.forEach((mid, idx) => {
      if (resChunk[idx]) timelines[mid] = resChunk[idx];
    });
  }

  const out = {
    ok: true,
    source: "worker_d1",
    partial: isPartial,
    expected_matches: expectedMatches,
    fetched_matches: fetchedMatches,
    puuid,
    riot_id: canonicalId,
    profile_icon_id: sumRes.data?.profileIconId ?? null,
    summoner_level: sumRes.data?.summonerLevel ?? null,
    rank_label: soloFmt.label,
    ranked_record: soloFmt.record,
    flex_rank_label: flexFmt ? flexFmt.label : null,
    flex_record: flexFmt ? flexFmt.record : null,
    queue_analyzed: queueLabel,
    matches,
    timelines,
  };

  if (!isPartial) {
    await env.DB.prepare(
      "INSERT INTO profile_cache (cache_key, payload_json, expires_at) VALUES (?, ?, ?) ON CONFLICT(cache_key) DO UPDATE SET payload_json = excluded.payload_json, expires_at = excluded.expires_at"
    )
      .bind(cacheKey, JSON.stringify(out), now + profTtl)
      .run();
  }

  return jsonResp(out);
}

async function handleScout(request, env) {
  if (!env.RIOT_API_KEY) return jsonResp({ ok: false, error: "RIOT_API_KEY no configurada en Worker." }, 503);
  const ip = getClientIp(request);
  const rl = await checkRateLimit(env, `scout:${ip}`, 30, 600);
  if (!rl.ok) return jsonResp({ ok: false, error: "Límite de scouting temporal alcanzado." }, 429);

  const body = await request.json().catch(() => null);
  const region = String(body?.region || "LAS").trim().toUpperCase();
  const platHost = PLATFORM_HOSTS[region];
  const regHost = REGIONAL_HOSTS[region];
  if (!platHost || !regHost) return jsonResp({ ok: false, error: "Región no soportada." }, 400);

  const rawList = Array.isArray(body?.riot_ids) ? body.riot_ids.slice(0, 5) : [];
  const now = Math.floor(Date.now() / 1000);
  const ttl = Number(env.SCOUT_CACHE_TTL_SEC || 1800);
  const results = {};
  const recentIdsByPlayer = {};

  for (const item of rawList) {
    const parsed = parseRiotId(item);
    if (!parsed) continue;
    const acc = await riotGet(
      `https://${regHost}/riot/account/v1/accounts/by-riot-id/${encodeURIComponent(parsed.gameName)}/${encodeURIComponent(parsed.tagLine)}`,
      env.RIOT_API_KEY
    );
    if (acc.status !== 200 || !acc.data?.puuid) continue;
    const puuid = acc.data.puuid;

    const cached = await env.DB.prepare("SELECT payload_json, expires_at FROM scout_cache WHERE puuid = ?")
      .bind(puuid)
      .first();
    if (cached && cached.expires_at > now) {
      try {
        const parsedCache = JSON.parse(cached.payload_json);
        if (Array.isArray(parsedCache.recent_ids)) {
          recentIdsByPlayer[parsed.full] = parsedCache.recent_ids;
          const { recent_ids: _omit, ...pubInfo } = parsedCache;
          results[parsed.full] = pubInfo;
          continue;
        }
      } catch (_) {}
    }

    const [lg, idsRes] = await Promise.all([
      riotGet(`https://${platHost}/lol/league/v4/entries/by-puuid/${puuid}`, env.RIOT_API_KEY),
      riotGet(`https://${regHost}/lol/match/v5/matches/by-puuid/${puuid}/ids?start=0&count=10`, env.RIOT_API_KEY),
    ]);
    const entries = Array.isArray(lg.data) ? lg.data : [];
    const recentIds = Array.isArray(idsRes.data) ? idsRes.data.slice(0, 10) : [];
    recentIdsByPlayer[parsed.full] = recentIds;

    const solo = entries.find((e) => e.queueType === "RANKED_SOLO_5x5") || entries[0] || null;
    let info = { rank: "Sin rango", tier: "unranked", wr: null, games: 0, tag: null, tag_type: null };
    if (solo) {
      const f = fmtLeagueEntry(solo);
      let tag = null;
      let tagType = null;
      if (f.games >= 15 && f.wr >= 56) {
        tag = "🔥 Peligro";
        tagType = "bad";
      } else if (f.games >= 15 && f.wr <= 46) {
        tag = "🎯 Punto débil";
        tagType = "good";
      }
      info = { rank: f.label.replace(/\s*\([^)]*\)$/, ""), tier: f.tier, wr: f.wr, games: f.games, tag, tag_type: tagType };
    }
    results[parsed.full] = info;
    await env.DB.prepare(
      "INSERT INTO scout_cache (puuid, payload_json, expires_at) VALUES (?, ?, ?) ON CONFLICT(puuid) DO UPDATE SET payload_json = excluded.payload_json, expires_at = excluded.expires_at"
    )
      .bind(puuid, JSON.stringify({ ...info, recent_ids: recentIds }), now + ttl)
      .run();
  }

  // Detección ligera de Premades / Dúos: >= 2 matchIds compartidos en las últimas 10 partidas
  const playerNames = Object.keys(recentIdsByPlayer);
  const adj = {};
  const sharedMap = {};
  for (const p of playerNames) adj[p] = new Set();
  for (let i = 0; i < playerNames.length; i++) {
    const a = playerNames[i];
    const setA = new Set(recentIdsByPlayer[a] || []);
    if (setA.size < 2) continue;
    for (let j = i + 1; j < playerNames.length; j++) {
      const b = playerNames[j];
      const listB = recentIdsByPlayer[b] || [];
      let common = 0;
      for (const mid of listB) {
        if (setA.has(mid)) common++;
      }
      if (common >= 2) {
        adj[a].add(b);
        adj[b].add(a);
        sharedMap[a] = Math.max(sharedMap[a] || 0, common);
        sharedMap[b] = Math.max(sharedMap[b] || 0, common);
      }
    }
  }
  const visited = new Set();
  let groupId = 0;
  for (const p of playerNames) {
    if (visited.has(p) || adj[p].size === 0) continue;
    groupId++;
    const stack = [p];
    const comp = [];
    while (stack.length > 0) {
      const cur = stack.pop();
      if (visited.has(cur)) continue;
      visited.add(cur);
      comp.push(cur);
      for (const nb of adj[cur]) {
        if (!visited.has(nb)) stack.push(nb);
      }
    }
    if (comp.length >= 2) {
      for (const m of comp) {
        if (results[m]) {
          results[m].premade_group = groupId;
          results[m].premade_size = comp.length;
          results[m].premade_shared = sharedMap[m] || 2;
        }
      }
    }
  }
  return jsonResp({ ok: true, results });
}

async function handleCoachTip(request, env) {
  if (!env.GEMINI_API_KEY) return jsonResp({ ok: false, error: "Coach IA no habilitado en el servidor." }, 503);
  const ip = getClientIp(request);
  const dailyLimit = Number(env.COACH_TIP_DAILY_LIMIT || 80);
  const now = Math.floor(Date.now() / 1000);
  const rlRow = await env.DB.prepare("SELECT hits, reset_at FROM rate_limits WHERE bucket_key = ?")
    .bind(`tip:${ip}`)
    .first();
  if (rlRow && rlRow.reset_at > now && rlRow.hits >= dailyLimit) {
    return jsonResp({ ok: false, error: "Cuota diaria de consejos IA alcanzada." }, 429);
  }

  const body = await request.json().catch(() => null);
  const phase = String(body?.phase || "champ_select").trim();
  // Riot Game Integrity: desactivar consejos tácticos situacionales en vivo (in_game) sin quemar cuota
  if (phase === "in_game") {
    return jsonResp({ ok: true, tip: "", disabled_in_game: true }, 200);
  }
  const champ = String(body?.champ || "").trim().slice(0, 32);
  const role = String(body?.role || "ADC").trim().slice(0, 16);
  const summoner = String(body?.summoner || "").trim().slice(0, 48);
  const buildStyle = String(body?.build_style || "").trim().slice(0, 48);
  const buildItems = Array.isArray(body?.build_items)
    ? body.build_items.slice(0, 8).map((x) => String(x).trim().slice(0, 40)).filter(Boolean).join(", ")
    : "";
  const opponent = String(body?.opponent || "no revelado").trim().slice(0, 32);
  const patch = String(body?.patch || "26.24").trim().slice(0, 16);
  const enemies = Array.isArray(body?.enemies) ? body.enemies.slice(0, 5).map((e) => String(e).slice(0, 24)).join(", ") : "";
  if (!champ) return jsonResp({ ok: false, error: "Falta el campeón." }, 400);

  const isSupport = /^(support|soporte|utility|sup)$/i.test(role);
  const supRule = isSupport
    ? "ROL SOPORTE: PROHIBIDO hablar de farmear, CS, súbditos, oleadas o líneas laterales; enfócate en arbustos, nivel 2 en bot, visión y peel/engage. "
    : "";
  const spellRule = summoner
    ? `Hechizos YA elegidos: ${summoner} (PROHIBIDO contradecirlos ni sugerir Purificación/Barrera/Curación si no están ahí). `
    : "";
  const buildRule = buildItems
    ? `Build ACTUAL recomendada en pantalla (${buildStyle || "Estándar"}): [${buildItems}]. PROHIBIDO mencionar, atribuirte ("tu ...") o recomendar cualquier ítem propio que NO esté literalmente en esa lista cerrada (jamás menciones Jak'Sho, Banshee, Zhonya, Randuin o Promesa si no aparecen ahí). `
    : "";
  const mechRule =
    "MECÁNICAS REALES: JAMÁS recomiendes Fajín de Mercurio/Purificación contra levantamientos/knockups (Malphite, Yasuo, Rell, Alistar) ni ítems AD en campeones AP. ";

  // Prompt armado 100% del lado del servidor (nunca prompt libre del cliente)
  const prompt =
    phase === "in_game"
      ? `Eres coach profesional de League of Legends (Parche ${patch}) en español Latinoamérica (LAS), tono constructivo y respetuoso (jamás frases tóxicas o agresivas). Responde en máximo 2 frases cortas, sin markdown. Nunca inventes nombres ni efectos falsos de habilidades o pasivas (usa Q, W, E, R o pasiva). ${supRule}${buildRule}${mechRule}Rol REAL: ${role}. Juego ${champ} contra ${enemies || opponent}. Explica cómo aprovechar la build mostrada y tu posicionamiento en las próximas peleas.`
      : `Eres coach profesional de League of Legends (Parche ${patch}) en español Latinoamérica (LAS), tono constructivo y respetuoso (jamás frases tóxicas o agresivas). Responde en máximo 2 frases cortas, sin markdown. Nunca inventes nombres ni efectos falsos de habilidades o pasivas (usa Q, W, E, R o pasiva). ${supRule}${spellRule}${mechRule}Rol REAL en esta partida: ${role}. Juego ${champ} contra ${opponent} (Enemigos: ${enemies || "desconocidos"}). Da el consejo clave de línea nivel 1-3 para este rol.`;

  const primaryModel = (env.GEMINI_MODEL || "gemini-3.5-flash-lite").trim();
  const fallbackModel = (env.GEMINI_FALLBACK_MODEL || "gemini-flash-lite-latest").trim();
  const modelsToTry = primaryModel === fallbackModel ? [primaryModel] : [primaryModel, fallbackModel];

  let lastStatus = 502;
  let usedModel = primaryModel;
  let tip = "";

  for (const m of modelsToTry) {
    usedModel = m;
    const resp = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(m)}:generateContent?key=${encodeURIComponent(env.GEMINI_API_KEY)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          contents: [{ parts: [{ text: prompt }] }],
          generationConfig: { temperature: 0.2, maxOutputTokens: 650 },
        }),
      }
    );
    lastStatus = resp.status;
    if (resp.status === 200) {
      const data = await resp.json();
      const parts = data?.candidates?.[0]?.content?.parts || [];
      tip = parts
        .filter((p) => p?.text && !p?.thought)
        .map((p) => String(p.text).trim())
        .join(" ")
        .trim();
      if (tip.length >= 12) break;
    } else if (resp.status !== 404 && resp.status !== 429 && resp.status < 500) {
      break;
    }
  }

  if (tip.length < 12) {
    return jsonResp({ ok: false, error: lastStatus === 200 ? "Respuesta vacía de IA." : `Gemini HTTP ${lastStatus}` }, 502);
  }

  // Solo consumir cuota diaria cuando Gemini respondió 200 OK con un consejo útil
  await checkRateLimit(env, `tip:${ip}`, dailyLimit, 86400);
  return jsonResp({ ok: true, tip, model: usedModel });
}

const ALLOWED_IMAGE_MIMES = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/webp": "webp",
};
const MAX_FEEDBACK_IMAGE_BYTES = 3 * 1024 * 1024; // 3 MB

function validateImageBytes(bytes, mime) {
  const ext = ALLOWED_IMAGE_MIMES[mime];
  if (!ext) return { ok: false, error: "Formato no permitido. Solo PNG, JPEG o WebP." };
  if (!bytes || bytes.byteLength === 0) return { ok: false, error: "La imagen está vacía." };
  if (bytes.byteLength > MAX_FEEDBACK_IMAGE_BYTES) {
    return { ok: false, error: "La imagen supera el límite máximo de 3 MB." };
  }
  const u8 = new Uint8Array(bytes);
  const isPng =
    u8.length >= 8 &&
    u8[0] === 0x89 && u8[1] === 0x50 && u8[2] === 0x4e && u8[3] === 0x47 &&
    u8[4] === 0x0d && u8[5] === 0x0a && u8[6] === 0x1a && u8[7] === 0x0a;
  const isJpg = u8.length >= 3 && u8[0] === 0xff && u8[1] === 0xd8 && u8[2] === 0xff;
  const isWebp =
    u8.length >= 12 &&
    u8[0] === 0x52 && u8[1] === 0x49 && u8[2] === 0x46 && u8[3] === 0x46 &&
    u8[8] === 0x57 && u8[9] === 0x45 && u8[10] === 0x42 && u8[11] === 0x50;
  if ((mime === "image/png" && !isPng) || (mime === "image/jpeg" && !isJpg) || (mime === "image/webp" && !isWebp)) {
    return { ok: false, error: "El contenido no corresponde a una imagen válida (PNG/JPEG/WebP)." };
  }
  return { ok: true, ext };
}

async function handleFeedback(request, env) {
  if (!env.DISCORD_WEBHOOK_URL) return jsonResp({ ok: false, error: "Feedback remoto no configurado." }, 503);
  const ip = getClientIp(request);
  const hourlyLimit = Number(env.FEEDBACK_HOURLY_LIMIT || 6);
  const rl = await checkRateLimit(env, `fb:${ip}`, hourlyLimit, 3600);
  if (!rl.ok) return jsonResp({ ok: false, error: "Límite de feedback alcanzado. Intenta más tarde." }, 429);

  const ctype = (request.headers.get("Content-Type") || "").toLowerCase();
  let rawCategory = "";
  let rawComment = "";
  let rawAccount = "Anónimo";
  let rawPatch = "--";
  let rawPhase = "IDLE";
  let rawVersion = "--";
  let imgBytes = null;
  let imgMime = "";
  let imgExt = "";

  if (ctype.includes("multipart/form-data") || ctype.includes("application/x-www-form-urlencoded")) {
    const form = await request.formData().catch(() => null);
    if (!form) return jsonResp({ ok: false, error: "Formulario inválido." }, 400);
    rawCategory = String(form.get("category") || "");
    rawComment = String(form.get("comment") || "");
    rawAccount = String(form.get("account") || "Anónimo");
    rawPatch = String(form.get("patch") || "--");
    rawPhase = String(form.get("phase") || "IDLE");
    rawVersion = String(form.get("app_version") || "--");
    const file = form.get("screenshot") || form.get("file");
    if (file && typeof file === "object" && typeof file.arrayBuffer === "function" && file.size > 0) {
      if (file.size > MAX_FEEDBACK_IMAGE_BYTES) {
        return jsonResp({ ok: false, error: "La imagen supera el límite máximo de 3 MB." }, 400);
      }
      imgMime = String(file.type || "").toLowerCase().trim();
      imgBytes = await file.arrayBuffer();
      const v = validateImageBytes(imgBytes, imgMime);
      if (!v.ok) return jsonResp({ ok: false, error: v.error }, 400);
      imgExt = v.ext;
    }
  } else {
    const body = await request.json().catch(() => null);
    rawCategory = String(body?.category || "");
    rawComment = String(body?.comment || "");
    rawAccount = String(body?.account || "Anónimo");
    rawPatch = String(body?.patch || "--");
    rawPhase = String(body?.phase || "IDLE");
    rawVersion = String(body?.app_version || "--");
    if (typeof body?.image_base64 === "string" && body.image_base64.trim()) {
      let b64 = body.image_base64.trim();
      imgMime = String(body?.image_mime || "").toLowerCase().trim();
      if (b64.startsWith("data:") && b64.includes(",")) {
        const [hdr, dataPart] = b64.split(",", 2);
        b64 = dataPart;
        if (!imgMime && hdr.includes(";")) imgMime = hdr.slice(5, hdr.indexOf(";")).toLowerCase().trim();
      }
      if (b64.length > MAX_FEEDBACK_IMAGE_BYTES * 1.4) {
        return jsonResp({ ok: false, error: "La imagen supera el límite máximo de 3 MB." }, 400);
      }
      try {
        const binStr = atob(b64);
        const u8 = new Uint8Array(binStr.length);
        for (let i = 0; i < binStr.length; i++) u8[i] = binStr.charCodeAt(i);
        imgBytes = u8.buffer;
      } catch {
        return jsonResp({ ok: false, error: "Imagen base64 inválida." }, 400);
      }
      const v = validateImageBytes(imgBytes, imgMime);
      if (!v.ok) return jsonResp({ ok: false, error: v.error }, 400);
      imgExt = v.ext;
    }
  }

  const category = ALLOWED_FEEDBACK_CATS.has(rawCategory.toLowerCase())
    ? rawCategory.toLowerCase()
    : "general";
  const trimmedComment = rawComment.trim().slice(0, 700);
  if (trimmedComment.length < 3) return jsonResp({ ok: false, error: "Comentario demasiado corto." }, 400);

  // Sanitizar menciones masivas de Discord
  const safeComment = trimmedComment.replace(/@(everyone|here)/gi, "[mencion]");
  const account = rawAccount.trim().slice(0, 48).replace(/@/g, "");
  const patch = rawPatch.trim().slice(0, 24);
  const phase = rawPhase.trim().slice(0, 24);
  const appVersion = rawVersion.trim().slice(0, 16) || "--";

  const embed = {
    title: `Nuevo Feedback (${category.toUpperCase()})`,
    description: safeComment,
    color: category === "bug" ? 15220823 : category === "idea" ? 5473256 : 3066993,
    fields: [
      { name: "Jugador", value: account || "Anónimo", inline: true },
      { name: "Versión", value: appVersion, inline: true },
      { name: "Parche", value: patch, inline: true },
      { name: "Fase", value: phase, inline: true },
    ],
  };

  let dResp;
  if (imgBytes && imgExt) {
    const attachName = `feedback.${imgExt}`;
    embed.image = { url: `attachment://${attachName}` };
    const discordForm = new FormData();
    discordForm.append(
      "payload_json",
      JSON.stringify({ username: "EloForge Feedback", embeds: [embed] })
    );
    discordForm.append("files[0]", new Blob([imgBytes], { type: imgMime }), attachName);
    dResp = await fetch(env.DISCORD_WEBHOOK_URL, {
      method: "POST",
      body: discordForm,
    });
  } else {
    const discordPayload = {
      username: "EloForge Feedback",
      embeds: [embed],
    };
    dResp = await fetch(env.DISCORD_WEBHOOK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(discordPayload),
    });
  }

  if (dResp.status < 200 || dResp.status >= 300) {
    return jsonResp({ ok: false, error: `Discord HTTP ${dResp.status}` }, 502);
  }
  return jsonResp({ ok: true, discord_sent: true, has_image: Boolean(imgBytes && imgExt) });
}

function timingSafeEqualStr(a, b) {
  const sa = String(a || "");
  const sb = String(b || "");
  if (!sa || !sb || sa.length !== sb.length) return false;
  let diff = 0;
  for (let i = 0; i < sa.length; i++) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

function sanitizeTelemetryText(raw, maxLen = 280) {
  let s = String(raw || "").replace(/[\r\n\t]+/g, " ").trim();
  s = s.replace(/[A-Za-z]:\\Users\\[^\\/\s"']+/gi, "[USER_PATH]");
  s = s.replace(/\/Users\/[^/\s"']+/gi, "[USER_PATH]");
  s = s.replace(/RGAPI-[A-Za-z0-9\-_]+/gi, "[REDACTED_KEY]");
  s = s.replace(/AIza[A-Za-z0-9\-_]{15,}/g, "[REDACTED_KEY]");
  s = s.replace(/(?:Bearer|Basic)\s+[A-Za-z0-9\-_.=+/]+/gi, "[REDACTED_TOKEN]");
  s = s.replace(/\b[A-Za-z0-9 _.-]{2,20}#[A-Za-z0-9]{2,6}\b/g, "[RIOT_ID]");
  return s.slice(0, maxLen);
}

async function handlePing(request, env) {
  const ip = getClientIp(request);
  const allowed = await checkRateLimit(env, `ping:${ip}`, 20, 3600);
  if (!allowed) {
    return jsonResp({ ok: false, error: "Demasiadas solicitudes." }, 429);
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, error: "JSON inválido." }, 400);
  }
  const installId = String(body?.install_id || "").trim().toLowerCase();
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(installId)) {
    return jsonResp({ ok: false, error: "install_id inválido." }, 400);
  }
  const appVersion = String(body?.app_version || "unknown").trim().slice(0, 20);
  const region = String(body?.region || "LAS").trim().toUpperCase().slice(0, 8);
  const isFrozen = body?.is_frozen ? 1 : 0;
  const now = Math.floor(Date.now() / 1000);

  await env.DB.prepare(
    `INSERT INTO app_pings (install_id, app_version, region, is_frozen, first_seen, last_seen, ping_count)
     VALUES (?, ?, ?, ?, ?, ?, 1)
     ON CONFLICT(install_id) DO UPDATE SET
       app_version = excluded.app_version,
       region = excluded.region,
       is_frozen = excluded.is_frozen,
       last_seen = excluded.last_seen,
       ping_count = app_pings.ping_count + 1`
  )
    .bind(installId, appVersion, region, isFrozen, now, now)
    .run();
  return jsonResp({ ok: true });
}

async function handleErrorReport(request, env) {
  const ip = getClientIp(request);
  const allowed = await checkRateLimit(env, `err:${ip}`, 15, 3600);
  if (!allowed) {
    return jsonResp({ ok: false, error: "Límite de reportes alcanzado." }, 429);
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, error: "JSON inválido." }, 400);
  }
  const appVersion = String(body?.app_version || "unknown").trim().slice(0, 20);
  const component = sanitizeTelemetryText(body?.component || "unknown", 48);
  const errorType = sanitizeTelemetryText(body?.error_type || "Error", 64);
  const message = sanitizeTelemetryText(body?.message || "", 260);
  if (!message) {
    return jsonResp({ ok: false, error: "Mensaje vacío." }, 400);
  }
  const rawFp = String(body?.fingerprint || `${component}:${errorType}:${message.slice(0, 80)}`).trim();
  const fingerprint = sanitizeTelemetryText(rawFp, 120);
  const now = Math.floor(Date.now() / 1000);

  await env.DB.prepare(
    `INSERT INTO error_logs (fingerprint, app_version, component, error_type, message, count, last_seen)
     VALUES (?, ?, ?, ?, ?, 1, ?)
     ON CONFLICT(fingerprint) DO UPDATE SET
       app_version = excluded.app_version,
       message = excluded.message,
       count = error_logs.count + 1,
       last_seen = excluded.last_seen`
  )
    .bind(fingerprint, appVersion, component, errorType, message, now)
    .run();
  return jsonResp({ ok: true });
}

async function handleAdminStats(request, env) {
  const expected = String(env.ADMIN_TOKEN || "").trim();
  if (!expected) {
    return jsonResp({ ok: false, error: "ADMIN_TOKEN no configurado." }, 503);
  }
  const provided = String(request.headers.get("X-Admin-Token") || "").trim();
  if (!timingSafeEqualStr(provided, expected)) {
    return jsonResp({ ok: false, error: "No autorizado." }, 401);
  }
  const now = Math.floor(Date.now() / 1000);
  const d1 = now - 86400;
  const d7 = now - 7 * 86400;
  const d30 = now - 30 * 86400;

  const summary = await env.DB.prepare(
    `SELECT
       COUNT(*) AS total_installs,
       SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END) AS dau,
       SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END) AS wau,
       SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END) AS mau,
       COALESCE(SUM(ping_count), 0) AS total_pings
     FROM app_pings`
  ).bind(d1, d7, d30).first();

  const versionsRes = await env.DB.prepare(
    `SELECT app_version,
            COUNT(*) AS installs,
            SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END) AS active_7d
     FROM app_pings
     GROUP BY app_version
     ORDER BY active_7d DESC, installs DESC`
  ).bind(d7).all();

  const regionsRes = await env.DB.prepare(
    `SELECT region, COUNT(*) AS installs
     FROM app_pings
     GROUP BY region
     ORDER BY installs DESC`
  ).all();

  const errorsRes = await env.DB.prepare(
    `SELECT id, fingerprint, app_version, component, error_type, message, count, last_seen
     FROM error_logs
     ORDER BY last_seen DESC, count DESC
     LIMIT 15`
  ).all();

  return jsonResp({
    ok: true,
    generated_at: now,
    summary: {
      total_installs: Number(summary?.total_installs || 0),
      dau: Number(summary?.dau || 0),
      wau: Number(summary?.wau || 0),
      mau: Number(summary?.mau || 0),
      total_pings: Number(summary?.total_pings || 0),
    },
    by_version: versionsRes?.results || [],
    by_region: regionsRes?.results || [],
    top_errors: errorsRes?.results || [],
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/v1/health") {
      return jsonResp({
        ok: true,
        service: env.APP_NAME || "EloForge",
        riot_configured: Boolean(env.RIOT_API_KEY),
        gemini_configured: Boolean(env.GEMINI_API_KEY),
        discord_configured: Boolean(env.DISCORD_WEBHOOK_URL),
      });
    }

    if (request.method === "GET" && path === "/v1/admin/stats") {
      return handleAdminStats(request, env);
    }

    if (!checkClientHeader(request, env)) {
      return jsonResp({ ok: false, error: "Cliente no autorizado." }, 401);
    }

    if (request.method === "GET" && path === "/v1/profile") {
      return handleProfile(request, env, url);
    }
    if (request.method === "POST" && path === "/v1/scout") {
      return handleScout(request, env);
    }
    if (request.method === "POST" && path === "/v1/coach-tip") {
      return handleCoachTip(request, env);
    }
    if (request.method === "POST" && path === "/v1/feedback") {
      return handleFeedback(request, env);
    }
    if (request.method === "POST" && path === "/v1/ping") {
      return handlePing(request, env);
    }
    if (request.method === "POST" && path === "/v1/error-report") {
      return handleErrorReport(request, env);
    }

    return jsonResp({ ok: false, error: "Ruta no encontrada." }, 404);
  },
};
