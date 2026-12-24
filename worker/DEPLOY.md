# Despliegue de EloForge en Cloudflare (Plan Gratuito)

Guía rápida para publicar el **Worker (API segura + D1)** y la **Landing legal en Cloudflare Pages** (requisito para solicitar la Riot Production Key).

## 1. Requisitos previos
- Cuenta gratuita en [Cloudflare](https://dash.cloudflare.com/).
- Node.js 18+ instalado (`node -v`).

## 2. Crear la base de datos D1 y aplicar el esquema
```bash
cd worker
npx wrangler login
npx wrangler d1 create eloforge-cache
```
Copia el `database_id` que imprime Wrangler y pégalo en `worker/wrangler.toml` donde dice `REPLACE_WITH_YOUR_D1_DATABASE_ID`.

Luego aplica las tablas:
```bash
npx wrangler d1 execute eloforge-cache --remote --file=./schema.sql
```

## 3. Cargar los secretos (NUNCA en `wrangler.toml`)
```bash
npx wrangler secret put RIOT_API_KEY
npx wrangler secret put DISCORD_WEBHOOK_URL
# Opcionales:
npx wrangler secret put GEMINI_API_KEY
npx wrangler secret put CLIENT_APP_TOKEN
```

## 4. Publicar el Worker
```bash
npx wrangler deploy
```
Verifica que responde:
```bash
curl https://eloforge-api.<tu-subdominio>.workers.dev/v1/health
```
Para conectar el cliente Python de EloForge al Worker, agrega en `.env`:
```env
WORKER_URL=https://eloforge-api.<tu-subdominio>.workers.dev
```
*(Con `WORKER_URL` activo, los usuarios ya no necesitan `RIOT_API_KEY`, `GEMINI_API_KEY` ni `DISCORD_WEBHOOK_URL` en su PC).*

## 5. Publicar la Landing Legal (`web/`) en Cloudflare Pages
1. En Cloudflare Dashboard → **Workers & Pages** → **Create** → **Pages** → **Connect to Git** (elige `Nahoi66/lol-coach`).
2. Configura:
   - **Build command:** *(dejar vacío)*
   - **Build output directory:** `web`
3. Cuando Riot Developer Portal te dé tu código de verificación de dominio, pégalo dentro de `web/riot.txt` y haz `git push` para que quede accesible en `https://<tu-dominio>/riot.txt`.
