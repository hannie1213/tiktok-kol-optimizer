# 用 Render 一键部署 Lumio

适合没有自己服务器、想最快上线的情况。全部放在新加坡机房，离东南亚商家最近。

**每月费用约 13 美元**：网站服务 Starter 7 美元 + PostgreSQL 数据库 Basic 256 MB 6 美元。
数据库独立存放，网站重新部署不会丢数据。

> 想用自己的云服务器（Docker + Caddy）部署，请看 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 一、第一次部署（约 10 分钟）

1. 用 GitHub 账号登录 <https://render.com>，在 Billing 里绑定一张银行卡。
2. 点右上角 **New → Blueprint**，选择 `tiktok-kol-optimizer` 仓库，分支选 `master`。
   Render 会读取仓库里的 `render.yaml`，自动创建：
   - 网站服务 `kol-optimizer`（Docker）
   - 数据库 `lumio-db`（PostgreSQL）
   - 随机生成的 `JWT_SECRET`（登录签名）和 `ADMIN_KEY`（运营后台密钥）
3. 页面会列出需要你填的变量，第一次可以**全部留空**，直接点 **Apply**。
4. 等 5 分钟左右，构建完成后打开 Render 给的网址（通常是 `https://kol-optimizer.onrender.com`），注册一个账号试用。
5. 之后每次合并代码到 `master`，Render 会自动重新部署。

## 二、打开运营后台

1. 在 Render 打开 `kol-optimizer` 服务 → **Environment**，找到 `ADMIN_KEY`，点眼睛图标复制。
2. 打开 `https://你的网址/admin.html`，粘贴这个密钥登录。
3. 在后台可以看用户、审核付款、开通套餐、清理演示账号。

`ADMIN_KEY` 等于后台密码，不要发给别人。怀疑泄露时在 Environment 里改成新的随机值（至少 16 位）即可。

## 三、收款设置（扫码付款）

- 收款码**不放在代码仓库里**：部署后打开 `/admin.html`，进入「系统状态 → 收款码」（也可以在「付款订单」点击「管理收款码」），上传你的 DuitNow / TNG 收款码图片（PNG / JPG，2 MB 以内）。图片保存在数据库里，重新部署不会丢，也只有已登录的商家在付款弹窗里才能看到。
- 在 Environment 里填 `PAY_PAYEE_NAME`（显示在收款码旁边的收款人名字）。
- 套餐直接以马币定价：Pro RM29 / 月、Team RM99 / 月（在 `backend/billing.py` 的 `PLANS` 里改）。
- 想在商家点“我已付款”时收到邮件，先完成第四部分，再填 `OPERATOR_EMAIL`。

## 四、开通邮件（推荐，用于验证邮箱、找回密码、续费提醒）

推荐 [Resend](https://resend.com)，每月免费 3000 封。

1. 注册 Resend，添加并验证你的域名（没有域名时可以先跳过邮件）。
2. 在 Render 的 Environment 里填：
   | 变量 | 填什么 |
   |---|---|
   | `SMTP_HOST` | `smtp.resend.com` |
   | `SMTP_USER` | `resend` |
   | `SMTP_PASSWORD` | Resend 的 API Key |
   | `SMTP_FROM` | `Lumio <no-reply@你的域名>` |
   | `APP_BASE_URL` | 你的网站网址，例如 `https://kol-optimizer.onrender.com`，末尾不要斜杠 |
3. 保存后服务会自动重启。注意：填了 `SMTP_HOST` 就必须填 `APP_BASE_URL`，否则网站会拒绝启动。

## 五、AI 投放助手（可选）

在 Environment 里填 `DEEPSEEK_API_KEY` 即可开启。不填时其他功能照常使用。

## 5.1 AI 视频与视频存储（可选）

- 填 `REPLICATE_API_TOKEN` 开启「AI 视频」。每条 5 秒 720p 约 0.18 美元，按套餐限量：免费 1 条 / 专业 10 条 / 团队 40 条每月。想改上限，填 `VIDEO_QUOTA_FREE`、`VIDEO_QUOTA_PRO`、`VIDEO_QUOTA_TEAM`。
- Render 每次重新部署都会清空服务器硬盘，所以建议配一个 Cloudflare R2 存储桶（10 GB 内免费，下载不收流量费）：
  1. Cloudflare 后台 → **R2** → **Create bucket**，名字如 `lumio-videos`，保持私有。
  2. R2 → **Manage R2 API Tokens** → **Create API token**，权限选 *Object Read & Write*，只授权这个桶。
  3. 把 `S3_ENDPOINT`（形如 `https://<账户ID>.r2.cloudflarestorage.com`）、`S3_BUCKET`、`S3_ACCESS_KEY_ID`、`S3_SECRET_ACCESS_KEY` 填进 Environment。
  
  配好后，生成完的视频会存进桶里，商家下载时拿到 10 分钟有效的私有链接；删除视频或注销工作区时桶里的文件一起删除。

## 5.2 付款提醒发到 Telegram（可选）

商家点「我已付款」或上传付款截图时，网站可以马上发 Telegram 消息给你：

1. 在 Telegram 里找 **@BotFather**，发 `/newbot` 创建机器人，拿到 token，填到 `TELEGRAM_BOT_TOKEN`。
2. 给你的机器人发一句话，然后打开 `https://api.telegram.org/bot<token>/getUpdates`，找到 `"chat":{"id":...}` 里的数字，填到 `TELEGRAM_CHAT_ID`。

## 六、绑定自己的域名

在 `kol-optimizer` 服务 → **Settings → Custom Domains** 添加域名，按提示在域名商那里加一条 CNAME 记录，HTTPS 证书自动签发。
绑定后把 `APP_BASE_URL` 改成新域名。

## 七、备份与注意事项

- 付费的 PostgreSQL 自带每日备份，可在 `lumio-db` → **Backups** 恢复。
- 没配 R2 存储桶时，“AI 视频”生成的文件存在服务器临时目录，重新部署后会清空（见 5.1）。
- Starter 方案是 0.5 核 CPU、512 MB 内存，适合起步阶段。用户多了以后，可在 Settings 里把网站升级到 Standard（25 美元/月）。

## 八、行业资讯（控制台「行业资讯」页）

在运营后台的「行业资讯」区域：

- **添加 RSS 源**：点推荐的 KrASIA、e27、Tech in Asia 一键添加，或填入任意 RSS / Atom 地址。网站每小时自动抓取新文章。
- **发布公众号文章**：微信没有开放公众号接口，所以把文章链接（`mp.weixin.qq.com/s/...`）粘贴进去，网站会自动读取标题、摘要和封面并发布。
- 每篇文章可以**置顶**或**隐藏**；隐藏后重新抓取也不会再出现。
- 如果你自己部署了公众号转 RSS 的工具（如 WeRSS），把它的 RSS 地址当作普通 RSS 源添加即可。这类工具不是微信官方的，可能失效或导致所用微信账号受限，请自行评估。
