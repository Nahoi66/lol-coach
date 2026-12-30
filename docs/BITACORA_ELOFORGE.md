# Bitácora Técnica de EloForge

**Versión actual:** `v1.8.2` *(candidata interna de pruebas)*  
**Parche objetivo:** Temporada 2026 (`26.24` / Data Dragon `16.24.1`, es_MX) · Listo para Temporada 2027 (`27.01`)  
**Última actualización:** 2026-12-29

---

## 1. Estado actual (`v1.8.2` — Candidata interna)

EloForge es un asistente de entrenamiento y análisis para League of Legends (escritorio Windows + segunda pantalla móvil por Wi-Fi), diseñado bajo el enfoque **Coach First**, universal para los **5 roles** (`TOP`, `JUNGLA`, `MID`, `ADC`, `SOPORTE`) y 100% alineado con **Riot Game Integrity** (cero lectura de memoria, cero timers de enfriamiento enemigos, cero shotcalling IA en partida y respeto estricto al Modo Streamer).

### Funcionalidades consolidadas
- **🏠 Perfil (Diagnóstico y Hábito):**
  - Hero de rango, winrate reciente vs. temporada y métricas estrictamente aisladas al **rol principal** por cola (`Solo/Dúo` y `Flexible` nunca se mezclan).
  - **🎯 Misión Prioritaria (5 partidas)** en tarjeta Hero superior: 1 objetivo calibrado al rol y rango actual con cierre manual 5/5 (`Antes vs. Durante`).
  - **Radar GPI (6 ejes)** calibrado por rol y liga (con eje `Utilidad` para Soporte y techos realistas).
  - **Diagnóstico Micro (0–14m) vs. Macro (14m+)** con Plan de Mejora por Etapa diferenciado por rol y **🗺️ Mapa de Calor de Muertes Post-Partida** (`map11.png`).
  - **🎯 Ciclo de Hábito & Progreso Real** (Evolución Real, Matchups Personales / Candidatos a Ban y Salud de Sesión de 4h).
- **⚔️ Champ Select (Fase 1 · 1 pantalla `≤ 900 px` en `1440×900`):**
  - **Draft estilo iTero:** 2 pestañas — **⭐ Tus Mains (`#1 → #N`)** con tus stats reales del rol (`WR%`, `GD@15` o `vis/p` en Soporte, badge `⚠️ Pick frío` y aviso honesto en autofill) y **✨ Ideales del Rol** (3 mejores picks generales + extras).
  - Diferenciación **Solo/Dúo (420)** vs. **Flexible (440)** + toggle opcional **🎙️ Premade 5 (en voz)**.
  - **Barra visual de Daño aliado** (`% Fís · % Mág · % Verd`) junto a píldoras de composición (`AD`, `AP`, `Frontline`, `CC`).
  - **Counters y Matchups**, **Hechizos**, **Plan de Línea · 2 Claves** (con rama dedicada a Jungla), **Evolución Soporte**, tablero visual **3×4 de Runas** y **Orden de Habilidades**.
  - **Botón `⚡ Aplicar todo`** (Runas + Hechizos respetando tecla de Destello `D`/`F` + Item Set preservando sets previos) y **switch opt-in `Auto al fijar`** (`False` por defecto, disparo único por lobby/campeón; jamás pickea ni banea).
- **🎮 En Partida (Fase 2 · 1 pantalla `≤ 900 px` en `1440×900`):**
  - Hero superior **🎯 Misión Prioritaria (X/5)** (seguimiento pasivo) + resumen compacto con retrato del campeón + desplegable `▾ Rendimiento (5)`.
  - **Build Dinámica en Vivo** (1er Back, barra `%` de oro en `➡️ Siguiente`, `Faltan Xg para completar`, límite estricto de 5 ítems comprables en Soporte + Evolución, soporte Misión Bot 2026 para botas en slot 8, Modo Build Completa con Elixires/swaps, y franja de 1 línea de Habilidades).
  - **Radar Enemigo & Resumen** (balance de daño rival `% Mágico / % Físico`, rango + `👥 Dúo/Premade`, etiquetas neutrales en `#ef-tooltip`), franja ultra-compacta **TU EQUIPO** y **📌 Plan Pre-Partida** estático (cero consejos IA en vivo).
- **📊 Historial (Fase 3):**
  - Tabla unificada con nota **FORGE**, resultado/PL capturado en vivo (espera LCU 15s + preservación en deduplicación Match-V5), Tickets calibrados por rol y borrado manual.
  - Desplegable **Coach First** (3 tarjetas: `🎯 Logro de entrenamiento`, `🏆 Resultado de partida`, `💡 Aprendizaje para la próxima`), franja **⚔️ Tu duelo directo**, tabla 5v5 completa y notas personales.
- **UX y Sistema de Temas:**
  - **UX y Sistema de Temas (`v1.8.2`):** **Obsidiana & Oro V2** (`#08090B` / `#141414` / `#0D0E10` / `#D6B574` / `#8D7145` / `#F5F0E6` / `#B5B0A7`, contraste WCAG `≥ 8.5:1`), **Clásico** 100% intacto, ítems comprados neutros en 2 cols móvil (`next_top = 546 px`), `1366×768` optimizado (`819 px`), confianza de muestra visible (`Sin historial reciente`, `Muestra baja`, `Muestra media`, `✓ Historial sólido` solo `≥ 10p`), y «Distribución estimada de daño» sin pesos ficticios de daño verdadero.
  - Auto-actualización en 1 clic desde GitHub Releases y diagnóstico anónimo opt-out (sin Riot ID ni datos de partida).

---

## 2. Arquitectura del sistema

| Capa | Componentes | Rol y alcance |
|---|---|---|
| **Cliente local (Python / Flask)** | `app.py`, `tray_launcher.py`, `config.py`, `preferences.py` | Servidor local `127.0.0.1:5000`, System Tray sin consola (`EloForge.exe`), almacenamiento aislado por cuenta en `%APPDATA%\EloForge\accounts\<slug>\`. |
| **Integración LoL (100% oficial)** | `lcu_client.py`, `live_client.py` | LCU local (Champ Select, Runas, Hechizos, Item Set, Ranked Stats) y Live Client Data `127.0.0.1:2999` (con bloqueo en 3 capas contra Replays y Espectador). |
| **Motor de Coaching y Datos** | `advisor.py`, `history.py`, `draft_review.py`, `champion_data.py`, `item_data.py`, `ddragon_sync.py` | Lógica determinista de Draft, Runas, Builds, Counters y revisión post-partida sobre Data Dragon `16.24.1` cacheado localmente. |
| **Motor de Misiones (`missions.py`)** | `missions.py` + `tests/test_missions.py` (17/17 OK) | Persistencia aislada por cuenta y cola (`training_mission.json`) con `threading.Lock` + escritura atómica (`.tmp` → `os.replace`), regla de congelamiento en ciclo activo y protección anti-gaming. |
| **Base de Meta (`meta_patch.json`)** | `meta_patch.json` + `meta_loader.py` | Perfiles por campeón/rol, sinergias, `key_abilities` (**173/173** campeones), **22 `opponent_punish_windows`** (feedback `1587531123779571744` cerrado con ✅), 5 Misiones de Rol sin año fijo y validación automática de sinergias imposibles. |
| **Backend Serverless (Cloudflare)** | `worker/` (`eloforge-api`) + D1 (`eloforge-cache`) | Proxy seguro para Riot API y Gemini (pre-partida/post-partida; `in_game` desactivado con `disabled_in_game: true`), caché D1 (`profile_cache`, `match_cache`, `timeline_cache`, `scout_cache`), protección contra respuestas parciales (`partial: true`), feedback y telemetría anónima (`app_pings`, `error_logs`). |
| **Landing Web (Cloudflare)** | `web/` (`eloforge.lol-coach.workers.dev`) | Sitio público con capturas en Obsidiana & Oro, enlace a último release, `privacy.html` y `terms.html`. |
| **Registro Riot Developer** | **Riot App `929236`** | Solicitud de Production API Key en curso; cumplimiento estricto de políticas (sin envío de datos LCU/Live Client al Worker, sin timers/shotcalling en vivo, respeto total a Modo Streamer). |

---

## 3. Seguridad y empaquetado

- `EloForge.spec` empaqueta exclusivamente `templates/`, `static/`, `meta_patch.json`, `coach.ico` y `build_config.json` (solo configuración pública `WORKER_URL` y `GITHUB_REPO`).
- Nunca se incluyen `.env`, `docs/`, `accounts/`, `ver_stats.py`, `leer_feedback.py` ni `actualizar_riot_key.bat`.
- Cada release pasa auditoría automatizada (`ENV_COUNT=0`, `ADMIN_TOKEN_HITS=0`, `USER_DATA_COUNT=0`, `BUILD_CONFIG_PRESENT=True`) y prueba de arranque aislado en carpeta temporal sin `.env`.

---

## 4. Pendientes futuros (Backlog priorizado)

1. **Profundización continua de fundamentos por parche (`27.01+`):**
   - Feedback `1587531123779571744` **cerrado con ✅ en `v1.8.1`** (5 Misiones de Rol sin año fijo, fundamentos 26.24 de oleadas/rutas/resets/macrojuego en los 5 roles y 22 `opponent_punish_windows` en `meta_patch.json`). Seguir ampliando `opponent_punish_windows` y ajustes del Parche `27.01`.
2. **Validación con testers reales en `TOP`, `JUNGLA` y `MID`:**
   - Probar en partidas reales el ranking `⭐ Tus Mains` (`#1 → #N`), las barras de GPI, la Misión Prioritaria 5p y las builds dinámicas en los 3 roles menos testeados hasta ahora (ya validados a fondo `ADC` y `SOPORTE`).
   - Recoger feedback real sobre tiempos de compra, `1er Back` y claridad de razones de Draft en esos 3 roles.
3. **Recolector automatizado post-aprobación de Riot (`App 929236`):**
   - Una vez aprobada la **Production API Key** (mayor límite de tasa), activar un pipeline periódico en servidor para refrescar métricas de meta por parche/rango (winrates, builds core, sinergias y counters de `meta_patch.json`) sin intervención manual y sin depender de la Dev Key de 24h.
4. **Mejoras de calidad de vida en estudio (`v1.8.x` / `v1.9.0`):**
   - Re-evaluar señales de GD@15 por campeón en `⭐ Tus Mains` cuando el historial local tenga timeline completo de las últimas 20 partidas.
   - Mantener suite de regresión (`test_missions.py`, `test_profile_partial_guard.py` y auditoría Playwright 1440×900 / 1366×768 / 390×844) como puerta obligatoria antes de cada release.
