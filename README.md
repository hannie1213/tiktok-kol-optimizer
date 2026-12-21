# Lumio — AI KOL optimizer for social-commerce sellers

**Lumio picks the creator lineup with the highest predicted GMV for your budget, then helps you run the whole campaign: outreach, contracts, results and AI insights.** Built for TikTok Shop and other social-commerce sellers in Southeast Asia (Malaysia, Indonesia, Thailand, the Philippines, Singapore and Vietnam).

[![CI](https://github.com/hannie1213/tiktok-kol-optimizer/actions/workflows/ci.yml/badge.svg)](https://github.com/hannie1213/tiktok-kol-optimizer/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.137-0B1220?logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-6E727A)

> 中文：Lumio 是面向东南亚社交电商卖家的 AI 达人投放优化工具。输入预算、品类和目标市场，几秒内给出预测 GMV 最高的达人阵容，并在同一个控制台里完成建联、合同、复盘和 AI 助手对话。界面支持中英文切换。部署指南：[docs/DEPLOY-RENDER.md](docs/DEPLOY-RENDER.md)。

Lumio is an independent tool. It is not affiliated with, endorsed by or sponsored by TikTok, FastMoss or any other platform; all trademarks belong to their owners.

---

## What a seller gets

| Area | What it does |
|---|---|
| **Optimizer** | Six optimization algorithms compete on your creator pool; the winning lineup comes with predicted GMV, ROI, a likely range and three risk profiles (aggressive / balanced / safe). |
| **Explainable picks** | Every creator comes with data-driven reasons ("Malaysia audience fit 92%", "engagement 87% above the category average"). |
| **Creator library** | Starts from ~300 real creators across six SEA markets; add your own by form, CSV / Excel (FastMoss exports supported) or the Lumio Creator Capture Chrome extension. Estimated fees are flagged until you enter real quotes. |
| **Data sources** | Import creator profiles, update analytics and settle campaigns using CSV, XLSX, JSON or the [push API](docs/API_SPEC.md#12-api-integrations). Operators can configure email, payments, AI and Telegram under `/admin.html#system`. |
| **Explore pool** | An opt-in shared pool of creators other sellers captured. New entries stay private until a second workspace confirms them or the operator approves them, so no fake data gets in. |
| **Campaigns & self-calibration** | Save a lineup as a campaign, log real GMV, and predictions recalibrate per market, category and creator. |
| **Collaborations, contracts, templates** | Outreach pipeline, message log, contract tracking and reusable message templates. |
| **AI copilot** | Chat in English or Chinese to run optimizations, query your library and review campaigns (DeepSeek; optional). |
| **AI Studio** | Sales-video storyboards and optional AI clips (Replicate; optional). |
| **Industry news & Seller Academy** | Operator-curated news feed and local-seller guides. |
| **Teams** | Shared workspaces with seats per plan. |

## Plans

The catalog and TNG checkout use Malaysian ringgit. Alipay checkout converts the full MYR price to CNY using a cached daily reference rate (ECB, with Frankfurter as a fallback) and rounds the total once to the nearest fen. Each order keeps its original amount. Existing Alipay QR codes work without re-uploading, and new orders ignore previous manual CNY prices. Without a valid rate, new Alipay orders pause while TNG stays available. Optimizer budgets and GMV use USD.

| | Free | Pro | Team |
|---|---|---|---|
| Price | RM0 | RM29 / month | RM99 / month |
| Optimization runs | 10 / month | 300 / month | Unlimited |
| AI copilot chats | 20 / month | 500 / month | Unlimited |
| AI video credits per workspace | 0 | 3 / month | 12 / month |
| Team seats | 1 | 3 | 10 |

Yearly terms cost 10 months. Pro has a 7-day free trial, and a referral gives both sides 30 extra days after the first subscription payment. Sellers choose an enabled wallet (TNG or Alipay), scan its code and submit a payment reference or receipt. The operator verifies the deposit in the wallet and confirms the order in `/admin.html` to activate a subscription or issue purchased credits.

**AI video** requires an active paid membership. Free, trial, demo and referral-only access are excluded. Included credits reset each UTC calendar month. A 5-second clip costs 1 credit and a 10-second clip costs 2. Failed generations return credits. Deleting a clip does not. Owners can buy 5 extra credits for RM20. These carry over and require an active paid plan to use. Spending them requires explicit consent and never triggers an automatic payment.

The site reserves an estimated US$0.25 per 5 seconds before submitting each generation, including attempts that later fail. The default site-wide budget is US$20 per UTC calendar month. Generation and pack purchases pause when the remaining budget cannot cover the requested clip or a full pack, respectively. Check current model pricing and set a spending limit with the provider where available. Actual charges may exceed the estimate.

---

## Run it locally

Requires Python 3.14 (3.13 works for development).

```bash
git clone https://github.com/hannie1213/tiktok-kol-optimizer.git
cd tiktok-kol-optimizer
pip install -r requirements.txt
uvicorn backend.main:app --reload          # Windows: start_server.bat
```

Open <http://localhost:8000/>. Choose **Get started free** to register or **Try live demo** for a temporary workspace. The budget calculator on the homepage uses fixed examples from the public seed library, without accessing a workspace or consuming quota. API docs are at <http://localhost:8000/docs> in development (switched off in production).

FastAPI serves `frontend/index.html` with `landing.js`, `landing.css`, `auth.css` and `console.css`. The font files and their licenses are in `frontend/fonts/`. Add new icon names to the Material Symbols subset as described in `NOTICE.txt`. After changing Tailwind classes or `frontend/src/input.css`, rebuild the stylesheet with `npm ci && npm run build:css`.

## Deploy

- **Render (recommended, ~US$13 / month, Singapore):** `render.yaml` is a one-click Blueprint. Step-by-step guide in Chinese: [docs/DEPLOY-RENDER.md](docs/DEPLOY-RENDER.md).
- **Your own server (Docker + Caddy):** [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

With `APP_ENV=production` the app refuses to start on an unsafe configuration (missing or short `JWT_SECRET`, wildcard CORS, auth bypass, free self-serve paid plans). The admin console's status card lists every optional feature that is still switched off (email, AI copilot, AI video, Telegram alerts, payment QR).

| Variable | Needed for |
|---|---|
| `DATABASE_URL` | PostgreSQL in production (SQLite when unset) |
| `JWT_SECRET`, `ADMIN_KEY` | Sign-in tokens and the operator console (Render generates both) |
| `APP_BASE_URL`, `SMTP_*`, `OPERATOR_EMAIL` | Email verification, password reset, renewal reminders, payment notices |
| `PAY_PAYEE_NAME` | TNG payee name. Upload each QR code and set the Alipay payee in `/admin.html`. |
| `DEEPSEEK_API_KEY` | AI copilot |
| `REPLICATE_API_TOKEN`, `S3_*` | AI video clips and their storage (Cloudflare R2) |
| `VIDEO_MONTHLY_BUDGET_USD`, `VIDEO_COST_PER_5S_USD` | Site-wide monthly video budget (set to 0 to pause) and estimated cost per 5 seconds |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Instant "a seller says they paid" alerts |

---

Before accepting customers, verify the WhatsApp and WeChat handles in `PAY_CONTACT` in `frontend/index.html`. They are used for manual payments, QR payment support and account recovery when SMTP is unavailable. Test the email links, a trial, and order approval with your own configuration.

## How the optimizer works

Choosing 5–8 creators out of a few hundred is a budget-constrained knapsack problem with audience overlap, far too large to brute-force. Lumio filters the pool by market, category and format, then runs six solvers and recommends the best lineup by the true objective (predicted GMV net of audience overlap):

| Algorithm | Role |
|---|---|
| Greedy Ranking | Two greedy fills (by GMV and by GMV/cost) plus 2-opt polishing; fast, deterministic default |
| Genetic Algorithm | Population search with tournament selection, crossover and elitism |
| Tabu Search | Local search with short-term memory and aspiration |
| Simulated Annealing | Temperature-driven acceptance of worse moves to escape local optima |
| Hill Climber | Naive local search, kept as a control |
| Random Search | Lower-bound baseline, never recommended |

Reproducible benchmark (`experiments/scalability.py`, $5,000 budget, mean of 10 seeds):

| Creator pool | Best algorithm | Best GMV | Hill Climber GMV | Uplift |
|:---:|:---|---:|---:|:---:|
| 50 | Genetic Algorithm | $41.1K | $27.6K | +49% |
| 100 | Genetic Algorithm | $50.1K | $27.1K | +85% |
| 200 | Genetic Algorithm | $61.0K | $26.0K | +135% |
| 500 | Genetic Algorithm | $73.5K | $24.4K | +201% |

Greedy Ranking ties the Genetic Algorithm within about 1% from 200 creators up while running 5–25× faster. Methodology and per-algorithm analysis: [docs/report_draft.md](docs/report_draft.md).

Each creator also gets a **CreatorScore** (followers, engagement, audience fit and GMV per dollar) and a tier (Nano < 10K, Micro < 100K, Macro < 1M, Mega). After campaigns finish, logged GMV feeds an EWMA calibration at global, market × category and creator level; it adjusts displayed predictions, never the ranking objective.

## Project layout

```
backend/     FastAPI app: auth, billing & QR payments, workspaces, creators, campaigns,
             collaborations, Explore pool, AI copilot, AI Studio, news, admin, jobs
engine/      Optimization algorithms, fitness function, scoring and explanations
frontend/    index.html (landing page + console), admin.html, legal.html, 404.html, Tailwind build
extension/   Lumio Creator Capture (Chrome MV3), downloadable from the console
data/        Seed library of real creators (FastMoss exports) and the merchant guide
experiments/ Benchmarks behind the report figures
docs/        Deployment guides, API spec, data sources, report
tests/       pytest suite (isolated from production data)
```

## Tests

```bash
pytest tests/ --tb=short
```

For an optional English and Chinese browser check, install the Python Playwright package and its Chromium browser, then run `python tools/check_site.py`. Set `CHROMIUM_PATH` to use an existing Chromium executable. This starts an isolated local API and checks the budget example, live demo, registration, yearly billing and cross-tab sign-out at phone and desktop widths.

The suite covers the algorithms, scoring, every API area (auth and tenant isolation, billing and payments, workspaces, the Explore pool, admin), production hardening, full Chinese/English parity and the brand palette. GitHub Actions runs it on every push and pull request to `dev` and `master`.

## License

MIT, see [LICENSE](LICENSE). Market multipliers are calibrated from public industry reports; sources are in [docs/data_source.md](docs/data_source.md).
