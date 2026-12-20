# 用 Render 一键部署 Lumio

适合没有自己服务器、想最快上线的情况。全部放在新加坡机房，离东南亚商家最近。

**每月费用约 13 美元**：网站服务 Starter 7 美元 + PostgreSQL 数据库 Basic 256 MB 6 美元。
数据库独立存放，网站重新部署不会丢数据。

> 想用自己的云服务器（Docker + Caddy）部署，请看 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 一、第一次部署（约 10 分钟）

1. 用 GitHub 账号登录 <https://render.com>，在 Billing 里绑定一张银行卡。
2. 点右上角 **New → Blueprint**，选择 `tiktok-kol-optimizer` 仓库，分支选包含新版的 `codex/lumio-commercial-site`。
   Render 会读取仓库里的 `render.yaml`，自动创建：
   - 网站服务 `kol-optimizer`（Docker）
   - 数据库 `lumio-db`（PostgreSQL）
   - 随机生成的 `JWT_SECRET`（登录签名）和 `ADMIN_KEY`（运营后台密钥）
3. 页面会列出需要你填的变量，第一次可以**全部留空**，直接点 **Apply**。
4. 等 5 分钟左右，构建完成后打开 Render 给的网址（通常是 `https://kol-optimizer.onrender.com`），注册一个账号试用。
5. 开启 Auto-Deploy 后，向所选分支推送代码会触发部署。已有服务只需在 Deploys 检查最新提交是否为 Live，无需重复创建。

## 二、打开运营后台

1. 在 Render 打开 `kol-optimizer` 服务 → **Environment**，找到 `ADMIN_KEY`，点眼睛图标复制。
2. 打开 `https://你的网址/admin.html`，粘贴这个密钥登录。
3. 在后台可以看用户、审核付款、开通套餐、清理演示账号。

`ADMIN_KEY` 等于后台密码，不要发给别人。怀疑泄露时在 Environment 里改成新的随机值（至少 16 位）即可。

## 已部署网站如何开通服务

打开 `/admin.html#system`，使用 Render → 你的 Web Service → Environment 中的 `ADMIN_KEY` 登录。在「系统状态」中操作。

| 功能 | 操作 | 如何核对 |
|---|---|---|
| 收款 | 在「扫码收款」分别设置 TNG 马币收款和支付宝人民币收款 | 用钱包扫码核对收款人。商家提交后，在「付款订单」核实到账再开通套餐 |
| 邮件 | 在 [Resend](https://resend.com/domains) 验证域名，在「邮件服务」填写发件邮箱、通知邮箱、网站 HTTPS 根网址及发信密钥 | 点击「发送测试」并检查通知邮箱。自定义域名需先在 Render 设置 `APP_BASE_URL` |
| AI 助手 | 点「配置服务」，填写 [DeepSeek](https://platform.deepseek.com/api_keys) 密钥 | 点「测试连接」，再确认账户余额 |
| AI 视频 | 填写 [Replicate](https://replicate.com/account/api-tokens) 令牌 | 点「测试连接」，按第 5.1 节设置持久存储 |
| Telegram | 按第 5.2 节取得机器人令牌和聊天 ID，填入可信会话的信息 | 点「发送测试」并查看该聊天 |

后台设置保存后立即生效。AI 测试只验证账号连接，实际生成按供应商定价计费。邮件和 Telegram 测试会向指定收件人发送真实消息。

后台保存的配置优先于下文的环境变量，移除后回退到环境变量。密钥加密保存在数据库里，不能在页面回看。默认从正式 `JWT_SECRET` 派生加密密钥。若要单独管理，请在首次保存前设置至少 32 个随机字符的 `SERVICE_CONFIG_SECRET`。更换有效加密密钥后需要重新输入配置。不要将密钥发到聊天、截图或公开仓库。

## 商家如何导入数据

1. 登录商家账号，进入「达人库」，在「达人广场」「店铺结算」或「分析平台」点击「导入或连接」。
2. 下载模板，用实际数据替换示例，上传 CSV、XLSX 或 JSON。每次最多 500 行。新增达人选「达人广场」，更新已有达人的指标选「分析平台」。
3. 店铺结算需先保存一份投放，再选择投放下载专属模板。用美元填写成交金额，无成交填 0。佣金和订单数可以整列留空。核对预览后再确认，确认会完成复盘并校准预测，无法覆盖。
4. 需要自动推送时，由正式工作区所有者进入「API 推送」生成专属密钥，按[接口文档](API_SPEC.md#12-api-integrations)让自己的系统发送数据。密钥只显示一次，可随时撤销。平台原生授权直连仍需另行审批和接入。

## 三、收款设置（扫码付款）

1. 打开 `/admin.html#system`，在「扫码收款」找到两个独立入口。升级后，原来未标明渠道的旧码停用，两张新码需要分别上传。没有可用收款码时，商家可以通过 WhatsApp 或微信联系你。
2. **TNG eWallet（MYR）** 点「设置收款人」填写钱包显示的名称，点「上传收款码」选择 TNG 收款码。Pro 每月 RM29，Team 每月 RM99。订单沿用原有小额优惠，以付款窗口显示的准确金额为准。
3. **支付宝（CNY）** 点「设置支付宝」，上传支付宝收款码，填写收款人、Pro 和 Team 人民币月价。季付按 3 个月，年付按 10 个月。核对预览，点「保存并启用」。人民币价格独立设置，不会自动换汇。以后只修改价格可保留原图。
4. 每张图片限 2 MB，支持 PNG、JPG、WebP。请上传允许付款人输入金额的长期收款码。请勿上传个人付款码、登录码或固定金额的临时订单码。保存前用对应钱包扫码核对收款人、币种和有效性。图片保存在数据库中，请勿提交到 GitHub。
5. 商家在「套餐与计费」选择套餐、周期和付款方式。请在「付款订单」核对实际到账的钱包、交易参考号、金额和币种，尤其是多笔金额相同的支付宝订单。确认到账后才会开通套餐。
6. 更换或停用收款码后，旧订单保留原金额。已经付款的商家可在原订单提交凭证，未付款的商家可点「尚未付款，重新选择」取消旧订单。请提醒已打开旧页面的商家刷新页面，不要向过期码付款。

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
绑定后把 `APP_BASE_URL` 改成新域名。若已在后台设置邮件服务，也请更新其中的网站根网址。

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
