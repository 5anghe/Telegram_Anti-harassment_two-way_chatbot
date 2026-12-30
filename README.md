<h1 align="center">🛡️ Telegram 双向聊天机器人</h1>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10+-blue.svg" alt="Python Version">
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License">
  <a href="https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot/stargazers">
    <img src="https://img.shields.io/github/stars/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot.svg?style=social&label=Star" alt="GitHub Stars">
  </a>
</p>

> 一个功能完善、支持 AI 驱动的 Telegram 双向聊天机器人，专为提升用户与管理员之间的沟通效率和安全性而设计。


<h2 align="center">🤝 特别感谢</h2>

<table>
<tr>
<td width="150" align="center"><a href="https://kfchost.com/center/routeflex"><img src="https://kfchost.com/center/assets/logo-eN3ROGdZ.png" width="72" alt="KFCHost"></a></td>
<td width="1000"><b><a href="https://kfchost.com/center/routeflex">KFCHost</a></b><br><b>东京出发，回国不绕路。</b><br>日本 VPS · RouteFlex 回国路径随心切，按省市、按运营商选路。<i>Cloud, your way.</i></td>
</tr>
<tr>
<td width="150" align="center"><a href="https://rfchost.com/"><img src="assets/sponsors/rfchost.svg" width="126" alt="RFCHost"></a></td>
<td width="1000"><b><a href="https://rfchost.com/">RFCHost</a></b><br><b>从这里，连接世界。</b><br>香港 / 美国 / 日本 / 新加坡全球节点，优化网络畅连全球。</td>
</tr>
<tr>
<td width="150" align="center"><a href="https://po0.io/"><img src="https://console.po0.io/templates/lagom2/assets/img/logo/logo_big.1237348440.png" width="84" alt="po0"></a></td>
<td width="1000"><b><a href="https://po0.io/">PortChannel Zero</a></b><br><b>企业级 VPS，个人也用得起。</b><br>70+ 数据中心，更快、更稳、更安全的云主机。</td>
</tr>
</table>

---

## 📜 目录

- [✨ 核心特性](#-核心特性)
- [🚀 快速开始 (Docker 推荐)](#-快速开始-docker-推荐)
- [日常设置](#日常设置)
- [限流处罚设置](#限流处罚设置)
- [人机验证管理](#人机验证管理)
- [Turnstile 验证页](#turnstile-验证页)
- [🛠️ 手动部署](#️-手动部署)
- [📖 使用指南](#-使用指南)
- [🔧 配置说明](#-配置说明)
- [🤝 贡献指南](#-贡献指南)
- [📄 许可证](#-许可证)

---

## ✨ 核心特性

| 特性 | 描述 |
| :--- | :--- |
| 💬 **话题群组管理** | 利用 Telegram Forum 功能，为每位用户创建独立对话线程，自动展示用户信息，便于消息追溯与管理。 |
| 🔁 **双向格式同步** | 双向保留消息回复、选段引用、富文本与媒体格式，并将后续文本、说明和媒体编辑同步到对应消息。 |
| 🤖 **AI 智能筛选** | 集成 Google Gemini API 及 OpenAI (兼容) API，可智能识别潜在的垃圾信息或恶意内容。支持动态切换模型和多模态识别。 |
| 🛡️ **人机验证系统** | 支持 Turnstile、AI 出题、本地题库。管理员可在 `/panel` 里开关和排序。 |
| ⚡ **高性能处理** | 基于 `asyncio` 的异步消息队列和多 Worker 并行处理机制，轻松应对高并发场景，杜绝消息堵塞。 |
| 🖼️ **多媒体支持** | 无缝转发图片、视频、音频、文档等多种媒体格式，并完整保留 Markdown 格式。 |
| ⚫ **黑名单管理** | 管理员可轻松拉黑/解封用户。启用自动解封时，临时封禁用户可通过当前启用的验证方式自助解封。 |
| 🛡️ **内容审查豁免** | 管理员可以为信任用户设置临时或永久豁免，跳过 AI 内容审查，提升沟通效率。 |
| 🔐 **权限控制** | 基于 Telegram ID 的多管理员权限系统，确保只有授权人员才能执行管理操作。 |
| 🤖 **智能自动回复** | 基于知识库的 AI 自动回复功能，在内容审查通过后自动回答用户问题，支持 Markdown 格式，管理员可随时查看自动回复内容。 |

---

## 🚀 快速开始 (Docker 推荐)

> [!TIP]\
> 我们强烈推荐使用 Docker 进行部署，这可以为您免去环境配置的麻烦。

1. 克隆项目并进入目录。

```bash
git clone https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot.git
cd Telegram_Anti-harassment_two-way_chatbot
```

2. 复制项目中的配置模板。

```bash
cp .env.example .env
```

3. 编辑 .env 文件，填入您的配置
```bash
nano .env
```

<details>
<summary>📝 .env 文件配置示例 (点击展开)</summary>

创建 `.env` 文件后，您可以将以下内容复制进去，并根据注释修改为您自己的配置：

```env
# --- 必需配置 ---

# Telegram Bot配置
# 从 @BotFather 获取您的 Bot Token
BOT_TOKEN=your_bot_token_here

# 您的Telegram话题群组ID
# 将机器人设为群组管理员后，在群组里发送 /getid ，机器人会自动回复群组ID
FORUM_GROUP_ID=-1001234567890

# 管理员ID（您的Telegram用户ID），多个ID用逗号分隔
ADMIN_IDS=123456789,987654321

# --- 可选配置 ---

# Gemini API配置 (如果您需要使用AI相关功能)
# 从 Google AI Studio 获取
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_BASE_URL=

# OpenAI API配置 (可选)
OPENAI_API_KEY=your_openai_api_key_here
OPENAI_BASE_URL=https://api.openai.com/v1

# 是否启用AI自动识别垃圾信息和恶意内容
ENABLE_AI_FILTER=true

# AI判断的置信度阈值（0-100），高于此值才会被认为是恶意内容
AI_CONFIDENCE_THRESHOLD=70

# --- 功能开关（首次在面板保存后，以数据库中的设置为准）---

# 是否启用新用户人机验证
VERIFICATION_ENABLED=true

# 是否启用黑名单用户自动解封机制
AUTO_UNBLOCK_ENABLED=true

# --- 数据库配置 ---
# 容器内路径，通常不需要修改
DATABASE_PATH=./data/bot.db

# --- 性能配置 ---

# 消息队列处理的worker数量
MAX_WORKERS=5

# 队列中消息的超时时间（秒）
QUEUE_TIMEOUT=30

# --- Turnstile 验证配置 ---
TURNSTILE_WEBAPP_URL=https://bot.example.com/verify
TURNSTILE_SITE_KEY=
TURNSTILE_SECRET_KEY=
TURNSTILE_BIND_HOST=127.0.0.1
TURNSTILE_BIND_PORT=8080
VERIFICATION_TIMEOUT=300
MAX_VERIFICATION_ATTEMPTS=3

# Bot每分钟最大处理消息数（每个用户）
MAX_MESSAGES_PER_MINUTE=30

# -- Watchtower 通知钩子（默认禁用，启用需去除配置的#注释） --

# Watchtower 使用 shoutrrr 作为统一通知系统（支持包括 Telegram 在内的等多种渠道）
#WATCHTOWER_NOTIFICATIONS=shoutrrr

# 填入 通知渠道 的钩子（以 Telegram 举例）
#WATCHTOWER_NOTIFICATION_URL=telegram://token@telegram?chats=channel-1[,chat-id-1,...]
```
</details>

--- 
> [!TIP]\
> 配置好 .env 文件，选择 Docker-compose / Docker 部署 Chatbot

### 使用 Docker Compose

从当前代码构建并启动。更新代码后，重新运行同一命令即可。

```bash
docker compose up -d --build
```

容器内验证服务监听 `8080`，Compose 把它映射到宿主机的 `127.0.0.1:8080`。可以通过 `.env` 中的 `TURNSTILE_BIND_PORT` 修改宿主机端口。现有数据库可以放在 `./data` 继续使用。

### 使用 Docker Run

```bash
docker build -t tg-antiharassment-bot:local .
docker run -d \
  --name tg-antiharassment-bot \
  --env-file .env \
  -e TURNSTILE_BIND_HOST=0.0.0.0 \
  -e TURNSTILE_BIND_PORT=8080 \
  -p 127.0.0.1:8080:8080 \
  -v "$(pwd)/data:/app/data" \
  --restart unless-stopped \
  tg-antiharassment-bot:local
```

## 日常设置

管理员私聊机器人发送 `/panel`。以下选项保存到 SQLite，下一次处理对应消息或验证时就会使用，无需重启。重启后保留已保存的设置。多位管理员同时操作时，过期按钮会提示刷新，避免覆盖他人的修改。

| 面板入口 | 可调内容 | 生效范围 |
|---|---|---|
| 限流处罚设置 | 每分钟上限 1 至 600 条、超限处罚 | 沿用最近 60 秒的计数，变更后首次超限重新警告 |
| 人机验证管理 | 首次验证、自助解封、验证方式和顺序、有效期 30 至 3600 秒、答错上限 1 至 20 次 | 修改后，未完成验证的用户需重新发消息获取入口。已通过的用户不受影响 |
| AI 内容审查 | 开启或关闭 | 影响后续的消息审核，独立于 AI 出题和自动回复。开启前需为当前提供商配置密钥 |
| 欢迎语设置 | 编辑、预览、确认保存、恢复默认 | 发送 `/start` 或未注册用户第一次私聊时显示。支持 1 至 1500 个字符的纯文本，最多使用 5 次 `{name}` 代入名字 |

数字可以点选预设，也可以点「自定义数值」。自定义数值和欢迎语编辑只接受管理员在私聊中直接回复机器人发出的输入提示，10 分钟内有效，回复「取消」退出。数字回复后立即保存，欢迎语需在预览后点击「确认保存」。

首次设置前，机器人沿用环境变量的初始值和内置欢迎语。面板不会改写 `.env`。密钥、管理员 ID、群组 ID 和 Turnstile 域名等部署配置仍通过环境变量管理。使用 Compose 修改环境变量后需重新创建容器，仅重启容器不会更新这些变量。

## 限流处罚设置

在 Telegram 中发送 `/panel`，打开「限流处罚设置」。点「每分钟上限」调整每位用户连续 60 秒内可发送的新消息数，初始值取自 `MAX_MESSAGES_PER_MINUTE`，默认 30 条。同一批相册按一条计算。首次超限时机器人会警告用户，超出的消息不会转发或排队，恢复后需要重新发送。用户成功回到限额内后，下一次超限会重新警告。

管理员可以随时更改连续超限的处理方式，保存到 SQLite 后立即生效，无需重启。更换规则后，仍在超限的用户会先收到新警告。已生效的限制和黑名单不随设置变更。

- **仅警告**。在恢复前拦截后续超限消息，不重复提醒，不封禁。
- **临时限制**。可选择 5、15 或 60 分钟。期间不转发消息或同步编辑。限制独立于黑名单，重启后仍然有效，到期自动解除。管理员可以用 `/unblock 用户ID` 提前解除。
- **永久封禁**。保留原有默认行为，收到警告后仍然超限的用户将被加入永久黑名单，需由管理员解封。

通过「AI 内容审查」关闭审查后（初始开关为 `ENABLE_AI_FILTER`），机器人跳过内容审查，不发送分析提示，也不为审查下载图片或转换静态贴纸。限流、人机验证、AI 出题及知识库自动回复仍按各自的设置运行。

## 人机验证管理

在 Telegram 里发送 `/panel`，点击「人机验证管理」。默认仅启用 Turnstile。要同时保留两个备用方式，点亮「AI 出题」和「本地题库」。用 ↑ 和 ↓ 调整顺序，最上方的已启用方式优先。只用聊天答题时，先启用题库或 AI，再关闭 Turnstile，无需部署验证网页。

- **首次验证**和**自助解封**可分开开关，共用同一套优先级。自助解封只适用于临时封禁。关闭首次验证期间不会将未验证用户永久标记为已通过。
- **AI 出题**沿用当前 AI 提供商，可在「AI 模型设置」中为 Gemini 或 OpenAI 单独选择「验证出题模型」。发送给模型的内容只有出题要求。开启 AI 出题无需开启 AI 内容审核。**本地题库**有 29 道题，无需 API 密钥。
- 服务端会跳过配置缺失的方式。AI 超时、出题格式不正确，或 Turnstile 服务端校验服务故障时，按顺序尝试下一项。用户答错、令牌被拒绝或用户设备加载不了页面时不会自动降低验证要求。没有可用方式时保留暂存消息，提示稍后重试。
- 同一用户同时只有一个有效验证。问答默认答错 3 次后暂停 300 秒，初始值分别取自 `MAX_VERIFICATION_ATTEMPTS` 和 `VERIFICATION_TIMEOUT`。面板中的「有效期」同时控制验证会话时限和问答暂停时长。「答错上限」仅适用于 AI 出题和本地题库。Turnstile 令牌和 Telegram 启动数据仍各自校验有效期，页面打开太久可重新打开。超过等待时间后再次发消息即可重新验证。验证通过后仍按原有规则审核和转发暂存消息。
- 首次在面板保存前，开关取自 `VERIFICATION_ENABLED` 和 `AUTO_UNBLOCK_ENABLED`。之后以 SQLite `settings` 表中的 `verification_policy` 为准，重启后保留。修改验证规则后旧验证失效，未完成验证的用户可再次发消息获取新入口，已通过的用户不受影响。

## Turnstile 验证页

Telegram Mini App 需要公网可访问的 HTTPS 地址。机器人进程会同时提供验证页、JavaScript 和服务端验证接口，可以在机器人所在服务器上用现有反向代理接入 HTTPS。

1. 在 Cloudflare 控制台创建 Turnstile 小组件，将验证页的主机名（如 `bot.example.com`）添加到允许列表。
2. 把站点密钥和服务端密钥写入 `.env` 的 `TURNSTILE_SITE_KEY` 和 `TURNSTILE_SECRET_KEY`，并把 `TURNSTILE_WEBAPP_URL` 配成实际的 `https://bot.example.com/verify`。
3. 启动机器人。在 HTTPS 反向代理中将 `GET /verify`、`POST /verify` 和 `GET /verify/app.js` 转发给机器人，保持请求方法和路径。以下是使用默认端口的 Caddy 配置。

   ```caddyfile
   bot.example.com {
       @verification path /verify /verify/app.js
       reverse_proxy @verification 127.0.0.1:8080
   }
   ```

4. 用一个尚未验证的 Telegram 账号私聊机器人，发送一条普通消息。点击机器人消息下方的「打开验证」，完成验证后确认这条消息出现在话题群。开启自助解封时，可用临时封禁的测试账号检查自助解封。

为支持面板随时切换，Turnstile 配置完整时，验证页随机器人启动。关闭 Turnstile 后，机器人不再发放或接受这种验证。

---

## 🛠️ 手动部署

如果您不想使用 Docker，也可以通过以下步骤手动部署。

#### 1. 克隆项目

```bash
git clone https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot.git
cd Telegram_Anti-harassment_two-way_chatbot
```

#### 2. 安装依赖

```bash
# 建议创建并激活虚拟环境
python -m venv venv
source venv/bin/activate  # Linux/Mac
# venv\Scripts\activate  # Windows

# 安装依赖
pip install -r requirements.txt
```

#### 3. 配置环境变量

复制 `.env.example` 文件为 `.env`，并填入您的配置。详细配置项请参考 Docker 部署部分的示例。

```bash
# 复制配置模板
cp .env.example .env

# 编辑.env文件
nano .env
```

#### 4. 运行Bot

```bash
python bot.py
```

---

## 📖 使用指南

### 🔑 获取必要信息

1.  **Bot Token**: 在 Telegram 中与 [@BotFather](https://t.me/BotFather) 对话，使用 `/newbot` 命令创建机器人即可获得。
2.  **话题群组 ID**: 创建一个超级群组 (Supergroup)，在设置中启用“话题”(Topics) 功能。然后将您的机器人添加为该群组的管理员。在群组中发送/getid，机器人会自动回复包含群组 ID 的信息。
3.  **Gemini API 密钥** (可选): 访问 [Google AI Studio](https://aistudio.google.com/api-keys) 创建并复制您的 API 密钥。

### 📜 命令列表

#### 用户命令
- `/start` - 启动机器人，显示欢迎信息。
- `/getid` - 显示当前用户/群组ID。
- `/help` - 显示帮助信息。

#### 管理员命令
- `/panel` - 打开管理面板
- `/block` - 对应话题直接发送永久拉黑用户。
- `/blacklist` - 查看当前的黑名单列表。
- `/stats` - 查看机器人运行统计信息。

> [!TIP]\
> 更多命令请查看相应功能介绍中的详细说明

---

### 🤖 自动回复功能

机器人支持基于知识库的智能自动回复功能，可以在内容审查通过后自动回答用户的问题。

#### 功能特点

- **严格基于知识库**：AI 只会根据知识库中的内容回答，不会编造信息
- **内容审查后触发**：自动回复仅在内容审查通过后执行
- **Markdown 格式支持**：自动回复支持 Markdown 格式，提供更好的阅读体验
- **管理员通知**：自动回复内容会同时发送给管理员，方便监控和管理

<details>
<summary>📝 更多详细说明 (点击展开)</summary>

#### 使用步骤

1. **开启自动回复**
   - 使用 `/autoreply` 命令打开管理菜单
   - 点击"开启自动回复"按钮

2. **添加知识库条目**
   - 方式一：在管理菜单中点击"添加知识条目"
   - 方式二：使用命令 `/autoreply add <标题> <内容>`
   - 示例：`/autoreply add 常见问题 这是问题的答案`

3. **管理知识库**
   - 使用 `/autoreply` 命令进入管理菜单
   - 点击"管理知识库"查看所有条目
   - 可以查看、编辑、删除知识条目

#### 命令说明

- `/autoreply` - 显示自动回复管理菜单
- `/autoreply on` - 开启自动回复
- `/autoreply off` - 关闭自动回复
- `/autoreply add <标题> <内容>` - 添加知识条目
- `/autoreply edit <ID> <标题> <内容>` - 编辑知识条目
- `/autoreply delete <ID>` - 删除知识条目
- `/autoreply list` - 列出所有知识条目

#### 工作流程

1. 用户发送消息
2. 系统进行内容审查（AI 垃圾信息检测）
3. 内容审查通过后，系统检查是否启用自动回复
4. 如果启用，系统根据知识库生成回复
5. 自动回复以 Markdown 格式发送给用户
6. 自动回复内容同时发送给管理员（回复用户消息）

#### 注意事项

- 自动回复仅在知识库中有相关内容时才会触发
- 如果知识库中没有相关内容，系统不会回复，等待管理员手动回复
- 建议定期更新知识库，添加常见问题和答案
</details>

---

### 🛡️ 内容审查豁免功能

机器人支持为信任用户设置内容审查豁免，被豁免的用户可以跳过 AI 内容审查，直接发送消息。

#### 功能特点

- **临时豁免**：支持设置指定小时数的临时豁免，到期后自动恢复审查
- **永久豁免**：支持设置永久豁免，适用于高度信任的用户
- **话题操作**：在用户话题中直接发送命令即可豁免该用户，操作便捷
- **状态查询**：可以随时查看用户的豁免状态和到期时间
- **灵活管理**：支持随时移除豁免，恢复内容审查

<details>
<summary>📝 更多详细说明 (点击展开)</summary>

#### 使用步骤

1. **在用户话题中豁免用户**（推荐）
   - 进入用户的话题
   - 发送 `/exempt permanent [原因]` 永久豁免
   - 或发送 `/exempt temp <小时数> [原因]` 临时豁免
   - 例如：`/exempt temp 24 临时测试`

2. **通过用户ID豁免**
   - 使用 `/exempt <user_id> permanent [原因]` 永久豁免
   - 或使用 `/exempt <user_id> temp <小时数> [原因]` 临时豁免

3. **查看豁免状态**
   - 在话题中发送 `/exempt` 查看该用户的豁免状态
   - 或使用 `/exempt <user_id>` 查看指定用户的豁免状态

4. **移除豁免**
   - 在话题中发送 `/exempt remove`
   - 或使用 `/exempt <user_id> remove`

#### 命令说明

**在话题中使用：**
- `/exempt` - 查看当前用户的豁免状态
- `/exempt permanent [原因]` - 永久豁免该用户
- `/exempt temp <小时数> [原因]` - 临时豁免该用户（例如：`/exempt temp 24`）
- `/exempt remove` - 移除该用户的豁免

**通过用户ID使用：**
- `/exempt <user_id>` - 查看指定用户的豁免状态
- `/exempt <user_id> permanent [原因]` - 永久豁免指定用户
- `/exempt <user_id> temp <小时数> [原因]` - 临时豁免指定用户
- `/exempt <user_id> remove` - 移除指定用户的豁免

#### 使用示例

```bash
# 在用户话题中永久豁免
/exempt permanent 信任用户，无需审查

# 在用户话题中临时豁免24小时
/exempt temp 24 临时测试

# 通过用户ID永久豁免
/exempt 123456789 permanent 管理员信任

# 移除豁免
/exempt remove
```

#### 工作流程

1. 管理员在用户话题中发送豁免命令
2. 系统记录豁免信息（永久或临时）
3. 用户发送消息时，系统检查豁免状态
4. 如果用户被豁免，跳过 AI 内容审查，直接转发消息
5. 临时豁免到期后，自动恢复内容审查

#### 注意事项

- 豁免功能仅跳过内容审查，其他功能（如速率限制、黑名单检查）仍然有效
- 临时豁免到期后会自动恢复审查，无需手动操作
- 建议谨慎使用永久豁免，仅对高度信任的用户使用
- 可以随时通过 `/exempt remove` 移除豁免
</details>

---

## 🔧 配置说明

所有配置项均通过 `.env` 文件进行管理。详细的变量说明请参考 [快速开始](#-快速开始-docker-推荐) 部分的 `.env` 文件示例。

---

## 🤝 贡献指南

欢迎任何形式的贡献！如果您有好的想法或发现了 Bug，请随时提交 Pull Request 或创建 Issue。

## 📄 许可证

本项目采用 [MIT 许可协议](LICENSE)。

## 🙏 致谢

- [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) - 优秀的 Telegram Bot 框架。
- [Google Gemini](https://ai.google.dev/) - 提供强大的 AI 能力。

---

<p align="center">
  如果这个项目对你有帮助，请给个 Star ⭐️
</p>
<p align="center">
  <a href="https://www.star-history.com/#Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot&type=date&legend=bottom-right">
    <img src="https://api.star-history.com/svg?repos=Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot&type=date&legend=bottom-right" alt="Star History Chart">
  </a>
</p>
