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

async function riotGet(url, apiKey) {
  const resp = await fetch(url, {
    headers: { "X-Riot-Token": apiKey, Accept: "application/json" },
  });
  if (resp.status !== 200) return { status: resp.status, data: null };
  return { status: 200, data: await resp.json() };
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
  if (cached && now - cached.cached_at < ttlSec) {
    try {
      return JSON.parse(cached.summary_json);
    } catch (_) {}
  }
  const { status, data } = await riotGet(
    `https://${regHost}/lol/match/v5/matches/${encodeURIComponent(matchId)}/timeline`,
    env.RIOT_API_KEY
  );
  if (status !== 200 || !data?.info?.frames) return null;

  const frames = data.info.frames;
  const gold15 = {};
  if (frames.length > 15 && frames[15].participantFrames) {
    for (const [pid, pf] of Object.entries(frames[15].participantFrames)) {
      if (pf && typeof pf.totalGold === "number") gold15[pid] = pf.totalGold;
    }
  }
  const deathsByPid = {};
  for (const fr of frames) {
    for (const ev of fr.events || []) {
      if (ev.type === "CHAMPION_KILL" && ev.victimId) {
        const key = String(ev.victimId);
        if (!deathsByPid[key]) deathsByPid[key] = { early: 0, late: 0, solo: 0 };
        if (Number(ev.timestamp || 0) < 840000) deathsByPid[key].early += 1;
        else deathsByPid[key].late += 1;
        if (!ev.assistingParticipantIds || ev.assistingParticipantIds.length === 0) {
          deathsByPid[key].solo += 1;
        }
      }
    }
  }
  const summary = { gold15, deathsByPid };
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
  const now = Math.floor(Date.now() / 1000);
  const cacheKey = `${region}:${parsed.full.toLowerCase()}:${queue}`;
  const profTtl = Number(env.PROFILE_CACHE_TTL_SEC || 480);
  const matchTtl = Number(env.MATCH_CACHE_TTL_DAYS || 21) * 86400;

  const cachedProf = await env.DB.prepare("SELECT payload_json, expires_at FROM profile_cache WHERE cache_key = ?")
    .bind(cacheKey)
    .first();
  if (cachedProf && cachedProf.expires_at > now) {
    try {
      return jsonResp({ ...JSON.parse(cachedProf.payload_json), cached: true });
    } catch (_) {}
  }

  // 1) Account-V1
  const accRes = await riotGet(
    `https://${regHost}/riot/account/v1/accounts/by-riot-id/${encodeURIComponent(parsed.gameName)}/${encodeURIComponent(parsed.tagLine)}`,
    env.RIOT_API_KEY
  );
  if (accRes.status === 401 || accRes.status === 403) {
    return jsonResp({ ok: false, error: "Clave Riot API en el servidor expiró o fue rechazada." }, 502);
  }
  if (accRes.status !== 200 || !accRes.data?.puuid) {
    return jsonResp({ ok: false, error: `No se encontró la cuenta ${parsed.full} (HTTP ${accRes.status}).` }, 404);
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

  await env.DB.prepare(
    "INSERT INTO profile_cache (cache_key, payload_json, expires_at) VALUES (?, ?, ?) ON CONFLICT(cache_key) DO UPDATE SET payload_json = excluded.payload_json, expires_at = excluded.expires_at"
  )
    .bind(cacheKey, JSON.stringify(out), now + profTtl)
    .run();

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
        results[parsed.full] = JSON.parse(cached.payload_json);
        continue;
      } catch (_) {}
    }

    const lg = await riotGet(`https://${platHost}/lol/league/v4/entries/by-puuid/${puuid}`, env.RIOT_API_KEY);
    const entries = Array.isArray(lg.data) ? lg.data : [];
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
      .bind(puuid, JSON.stringify(info), now + ttl)
      .run();
  }
  return jsonResp({ ok: true, results });
}

async function handleCoachTip(request, env) {
  if (!env.GEMINI_API_KEY) return jsonResp({ ok: false, error: "Coach IA no habilitado en el servidor." }, 503);
  const ip = getClientIp(request);
  const dailyLimit = Number(env.COACH_TIP_DAILY_LIMIT || 25);
  const rl = await checkRateLimit(env, `tip:${ip}`, dailyLimit, 86400);
  if (!rl.ok) return jsonResp({ ok: false, error: "Cuota diaria de consejos IA alcanzada." }, 429);

  const body = await request.json().catch(() => null);
  const phase = String(body?.phase || "champ_select").trim();
  const champ = String(body?.champ || "").trim().slice(0, 32);
  const role = String(body?.role || "ADC").trim().slice(0, 16);
  const opponent = String(body?.opponent || "no revelado").trim().slice(0, 32);
  const patch = String(body?.patch || "26.24").trim().slice(0, 16);
  const enemies = Array.isArray(body?.enemies) ? body.enemies.slice(0, 5).map((e) => String(e).slice(0, 24)).join(", ") : "";
  if (!champ) return jsonResp({ ok: false, error: "Falta el campeón." }, 400);

  // Prompt armado 100% del lado del servidor (nunca prompt libre del cliente)
  const prompt =
    phase === "in_game"
      ? `Eres coach de League of Legends (Parche ${patch}) en español Latinoamérica (LAS). Responde en máximo 2 frases cortas, sin markdown. Nunca inventes nombres de habilidades (usa Q, W, E, R o pasiva). Juego ${champ} (${role}) contra ${enemies || opponent}. Da 1 consejo concreto de posicionamiento e ítems para ganar las próximas peleas.`
      : `Eres coach de League of Legends (Parche ${patch}) en español Latinoamérica (LAS). Responde en máximo 2 frases cortas, sin markdown. Nunca inventes nombres de habilidades (usa Q, W, E, R o pasiva). Mi línea: ${role}. Juego ${champ} contra ${opponent} (Enemigos: ${enemies || "desconocidos"}). Da el consejo clave de runas/línea nivel 1-3.`;

  const model = (env.GEMINI_MODEL || "gemini-2.5-flash").trim();
  const resp = await fetch(
    `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(env.GEMINI_API_KEY)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contents: [{ parts: [{ text: prompt }] }],
        generationConfig: { temperature: 0.2, maxOutputTokens: 650 },
      }),
    }
  );
  if (resp.status !== 200) return jsonResp({ ok: false, error: `Gemini HTTP ${resp.status}` }, 502);
  const data = await resp.json();
  const parts = data?.candidates?.[0]?.content?.parts || [];
  const tip = parts
    .filter((p) => p?.text && !p?.thought)
    .map((p) => String(p.text).trim())
    .join(" ")
    .trim();
  if (tip.length < 12) return jsonResp({ ok: false, error: "Respuesta vacía de IA." }, 502);
  return jsonResp({ ok: true, tip, model });
}

async function handleFeedback(request, env) {
  if (!env.DISCORD_WEBHOOK_URL) return jsonResp({ ok: false, error: "Feedback remoto no configurado." }, 503);
  const ip = getClientIp(request);
  const hourlyLimit = Number(env.FEEDBACK_HOURLY_LIMIT || 6);
  const rl = await checkRateLimit(env, `fb:${ip}`, hourlyLimit, 3600);
  if (!rl.ok) return jsonResp({ ok: false, error: "Límite de feedback alcanzado. Intenta más tarde." }, 429);

  const body = await request.json().catch(() => null);
  const category = ALLOWED_FEEDBACK_CATS.has(String(body?.category || "").toLowerCase())
    ? String(body.category).toLowerCase()
    : "general";
  const rawComment = String(body?.comment || "").trim().slice(0, 700);
  if (rawComment.length < 3) return jsonResp({ ok: false, error: "Comentario demasiado corto." }, 400);

  // Sanitizar menciones masivas de Discord
  const safeComment = rawComment.replace(/@(everyone|here)/gi, "[mencion]");
  const account = String(body?.account || "Anónimo").trim().slice(0, 48).replace(/@/g, "");
  const patch = String(body?.patch || "--").trim().slice(0, 24);
  const phase = String(body?.phase || "IDLE").trim().slice(0, 24);

  const discordPayload = {
    username: "EloForge Feedback",
    embeds: [
      {
        title: `Nuevo Feedback (${category.toUpperCase()})`,
        description: safeComment,
        color: category === "bug" ? 15220823 : category === "idea" ? 5473256 : 3066993,
        fields: [
          { name: "Jugador", value: account || "Anónimo", inline: true },
          { name: "Parche", value: patch, inline: true },
          { name: "Fase", value: phase, inline: true },
        ],
      },
    ],
  };

  const dResp = await fetch(env.DISCORD_WEBHOOK_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(discordPayload),
  });
  if (dResp.status < 200 || dResp.status >= 300) {
    return jsonResp({ ok: false, error: `Discord HTTP ${dResp.status}` }, 502);
  }
  return jsonResp({ ok: true, discord_sent: true });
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

    return jsonResp({ ok: false, error: "Ruta no encontrada." }, 404);
  },
};
