# Telegram 防骚扰双向聊天机器人

用户私聊机器人，管理员在 Telegram 群组的话题里回复。每位用户在当前管理群使用一个主话题，多位管理员可以在同一个群里接待来信，无需公开个人账号。

机器人支持文字、图片、视频、语音、文件和相册等消息。它会保存两侧的消息对应关系，尽量保留引用回复，并同步 Telegram 允许编辑的内容。

[快速部署](#快速部署) · [管理面板](#管理面板) · [话题管理](#话题管理) · [接入 Turnstile](#接入-turnstile) · [接入 AI](#接入-ai) · [命令速查](#命令速查) · [更新与备份](#更新与备份) · [致谢](#致谢)

## 快速部署

下面用 Docker Compose 和本地题库跑通首次对话。机器人通过长轮询接收 Telegram 消息，这种配置只需要服务器能访问 Telegram Bot API，无需域名、入站公网端口或 AI 密钥。

### 1. 准备机器人和管理群

1. 在 [@BotFather](https://t.me/BotFather) 发送 `/newbot` 创建机器人，保存 Bot Token。
2. 新建一个私密超级群，开启「话题」。把机器人设为群管理员，授予管理话题和发送消息的权限。建议同时授予删除消息权限，方便在消息映射写入失败后撤回未配对的转发副本。
3. 准备管理群的数字 ID 和管理员个人的数字 ID。暂时不知道 ID 时，可以按下一步说明先启动一次。

群成员能看到用户发来的消息，以及用户信息卡中的姓名、Telegram ID 和用户名。请只邀请可信成员。管理员在用户话题里直接发出的普通消息会传给用户，内部讨论请另开话题。

### 2. 配置并启动

安装 Git、Docker 和 Docker Compose v2，然后在服务器执行以下命令。

```bash
git clone https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot.git
cd Telegram_Anti-harassment_two-way_chatbot
cp -n .env.example .env
chmod 600 .env
```

编辑 `.env`，将下面的示例值换成自己的信息。使用本地题库时，清空示例中的 AI 密钥和 Turnstile 地址，明确关闭 AI 内容审查。其他选项可以保留示例值。

```dotenv
BOT_TOKEN=替换为机器人的令牌
FORUM_GROUP_ID=-1001234567890
ADMIN_IDS=123456789,987654321

VERIFICATION_ENABLED=true
AUTO_UNBLOCK_ENABLED=true
ENABLE_AI_FILTER=false
GEMINI_API_KEY=
OPENAI_API_KEY=
TURNSTILE_WEBAPP_URL=
TURNSTILE_SITE_KEY=
TURNSTILE_SECRET_KEY=
```

```bash
docker compose up -d --build
docker compose ps
```

**如何获取 ID**　如果还不知道 ID，先把 `FORUM_GROUP_ID=` 和 `ADMIN_IDS=` 留空，填好 `BOT_TOKEN` 后启动。在管理群里发送 `/getid` 获取群 ID 和发信人的 ID。其他管理员也可以私聊机器人发送 `/getid`。将群 ID 连同负号写回 `.env`，多个管理员 ID 用英文逗号分隔，再执行 `docker compose up -d --force-recreate`。

### 3. 启用本地题库并试发消息

> **新数据库默认只启用 Turnstile。** 没有配置 Turnstile 时，请先在面板开启本地题库，否则新用户会收到「验证服务暂不可用」。

1. 管理员私聊机器人发送 `/panel`，进入「人机验证管理」。先开启「本地题库」，再关闭「Turnstile」，确认「验证顺序」中显示本地题库。
2. 用另一个未验证的账号私聊机器人。`/start` 会显示欢迎语，再发一条普通消息才会触发验证。
3. 答对后，检查管理群中是否出现该用户的话题、用户信息卡和刚才的消息。首次验证前暂存的消息会继续处理，无需重复发送。
4. 管理员用自己的账号在该话题里回复，确认用户收到机器人发来的消息。不要以匿名管理员或频道身份发送，机器人需要识别个人 ID。

## 管理面板

管理员私聊发送 `/panel` 即可管理。权限由 `ADMIN_IDS` 决定。自定义数值和欢迎语需要在私聊中回复机器人的输入提示。

| 面板入口 | 可以做什么 |
| --- | --- |
| 人机验证管理 | 分别开关首次验证和自助解封，调整三种验证方式的开关、顺序、有效期和答错上限 |
| 限流处罚设置 | 调整每分钟消息上限，选择仅警告、临时限制或永久封禁 |
| 欢迎语设置 | 编辑、预览或恢复默认欢迎语。用 `{name}` 插入用户的名字 |
| AI 内容审查 | 开关垃圾消息检测。关闭后跳过审查所需的图片下载和处理 |
| AI 模型设置 | 切换 Gemini 或 OpenAI，分别选择审查、出题和回复使用的模型 |
| 自动回复管理 | 开关自动回复，添加、编辑、删除知识库条目 |
| 所有用户信息 | 分页查看用户资料和状态 |
| 黑名单管理 | 查看封禁类型和原因，解除封禁 |
| 豁免名单管理 | 管理临时或永久的内容审查豁免 |
| 被过滤消息 | 复查被拦截的消息、发送者和拦截原因 |

### 验证顺序和失败处理

首次验证和临时拉黑后的自助解封共用一套验证顺序。点方式名称开关，点「↑ 上移」「↓ 下移」调整优先级。每次只需通过一种验证。

| 验证方式 | 需要准备 | 用户操作 |
| --- | --- | --- |
| 本地题库 | 无需外部服务 | 在聊天中点选答案 |
| AI 出题 | 当前 AI 提供商的密钥和可用模型 | 在聊天中回答动态生成的选择题 |
| Turnstile | 公网 HTTPS 地址和 Cloudflare Turnstile 密钥 | 从私聊按钮打开 Telegram Mini App 完成验证 |

例如，把 Turnstile 放在首位、本地题库放在第二位。密钥未配置或机器人无法连接 Cloudflare 校验接口时，机器人会尝试下一项。用户答错、Turnstile 判定未通过或手机网页加载失败，都不会直接切换到下一项。

- 默认验证有效期为 300 秒，可设为 30 至 3600 秒。问答默认连续答错 3 次后暂停一个有效期，可设为 1 至 20 次。
- 修改验证策略后，旧验证入口会失效。未完成的用户重新发消息即可获取新入口，已通过的用户无需重验。
- 自助解封只适用于临时拉黑。解封后按提示重发消息。永久封禁需要管理员解除。

### 限流和封禁

**默认每人每分钟 30 条，收到警告后继续超限会被永久封禁。** 首次超限的消息不会转发。建议上线前按实际需求检查「限流处罚设置」，可把每分钟上限改为 1 至 600 条。

| 继续超限时的处理 | 如何恢复 |
| --- | --- |
| 仅警告 | 超限消息不转发，恢复到限额内即可继续发送 |
| 限制 5、15 或 60 分钟 | 到期自动解除，管理员也可用 `/unblock` 提前解除 |
| 永久封禁 | 加入永久黑名单，需管理员解除 |

调整处罚规则不会撤销已生效的处罚。内容审查豁免也不会跳过验证、限流或黑名单检查。

## 接入 Turnstile

机器人进程内置验证网页和校验接口，无需单独部署前端。已有 HTTPS 网站可以保留原首页，只把两个路径转发给机器人。

1. 在 [Cloudflare Turnstile](https://developers.cloudflare.com/turnstile/get-started/widget-management/dashboard/) 创建小组件，将实际访问的主机名加入允许列表。例如，验证地址为 `https://bot.example.com/verify` 时，填写 `bot.example.com`。
2. 在 `.env` 填写以下配置。网址必须使用 HTTPS，路径固定为 `/verify`，不要添加末尾斜杠、查询参数或片段。Secret Key 只保存在服务端。

```dotenv
TURNSTILE_WEBAPP_URL=https://bot.example.com/verify
TURNSTILE_SITE_KEY=替换为站点密钥
TURNSTILE_SECRET_KEY=替换为服务端密钥
TURNSTILE_BIND_PORT=8080
```

3. 执行 `docker compose up -d --force-recreate`。仓库里的 Compose 将容器内的 `8080` 映射到宿主机 `127.0.0.1:8080`。如果端口已占用，修改 `TURNSTILE_BIND_PORT` 并同步修改下面的代理端口。
4. 在该域名现有的 Nginx 或 OpenResty HTTPS `server` 块中加入以下规则。示例假定代理能直接访问宿主机回环地址。使用独立容器网络时，请改用代理可达的机器人服务地址。

```nginx
location = /verify {
    access_log off;
    proxy_pass http://127.0.0.1:8080;
}

location = /verify/app.js {
    proxy_pass http://127.0.0.1:8080;
}
```

5. 检查配置并重载代理。确保 `GET /verify`、`POST /verify` 和 `GET /verify/app.js` 均能到达机器人，保留查询参数，并在反向代理和 CDN 中禁用这两个路径的缓存。
6. 进入 `/panel` →「人机验证管理」，开启 Turnstile 并移到首位。可保留本地题库作为备用。用未验证账号从 Telegram 私聊按钮打开网页，完成验证并检查消息是否进入管理群。

直接在普通浏览器里打开 `/verify` 只能检查页面是否可达。真正的验证需要 Telegram 提供的 `initData`，机器人还会通过 [Cloudflare Siteverify](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/) 核对验证结果、主机名、操作名和本次会话。

## 接入 AI

在 `.env` 配置要使用的提供商。使用 Gemini 时填写 `GEMINI_API_KEY`，使用 OpenAI 时填写 `OPENAI_API_KEY`。需要自定义接口地址时，分别设置 `GEMINI_BASE_URL` 或 `OPENAI_BASE_URL`。修改后执行 `docker compose up -d --force-recreate`，再进入「AI 模型设置」选择提供商和可用模型。新数据库默认选择 Gemini。

三项功能可以独立开关。

- **内容审查** 检查文字、媒体说明、照片和静态贴纸。`.env.example` 默认开启审查，快速部署示例将其关闭。未配置所选提供商的密钥时，消息会跳过 AI 判定。
- **AI 出题** 在「人机验证管理」中启用。生成题目失败时，机器人会尝试顺序中下一种已启用的方式。
- **自动回复** 默认关闭。先在「自动回复管理」添加知识条目，再开启自动回复。收到文字消息后，机器人先转给管理员，再根据知识库尝试回答，回复会同步到管理群话题。

启用审查或自动回复时，相关消息内容、图片或知识库文本会发送给所选 AI 服务。请按服务商的数据处理和计费规则决定是否启用。

## 话题管理

用户私聊由机器人送到当前主话题。管理员以个人账号在主话题回复，消息才会传给用户。话题关闭时，机器人会优先重开并重试。Telegram 明确报告主话题已不存在时，机器人会保留旧话题记录，创建替代话题并重发当前消息。单次投递最多尝试重开一次、重建一次。验证状态、黑名单、豁免和已有消息映射会保留。对旧话题映射的引用会降级为普通消息，旧话题中的编辑也不会同步到当前对话。

- 在管理群使用 `/topics 用户ID` 查看主话题、已知的历史话题和尚待确认的记录。在已知话题内可只用 `/topics`，新用户信息卡也有「话题历史」入口。
- 要恢复旧绑定或选定重复话题，在决定保留的普通话题里使用 `/bind 用户ID`。也可在历史列表点「设为主话题」。请核对当前与目标话题，并由发起操作的管理员在两分钟内确认或取消。绑定与状态变更后请重新发起。已知属于其他用户、有归属冲突或已确认失效的话题无法接管。
- 切换后，旧话题保留聊天记录。可以在历史列表对当前群的非主话题点「关闭」并确认。在非主话题或未绑定话题回复时，会提示未送达。归属明确时，提示会附当前主话题链接。
- 旧用户信息卡上的封禁、豁免按钮会失效。可在当前主话题使用 `/block`、`/exempt`，或在私聊按用户 ID 操作。

话题归属和变更审计存于 SQLite 的 `forum_topics` 与 `forum_topic_events`，可追踪状态、时间、原因及可识别的操作者。Telegram Bot API 无法列举全部现有话题。没有数据库证据的旧话题需要管理员核对目标话题内容与用户 ID 后手动绑定。建话题请求超时、响应丢失或 SQLite 写绑定失败时，机器人会保留待确认记录，暂停对此用户重复建话题。请用 `/topics 用户ID` 查看记录，在确认找到的话题或人工创建的正确话题内使用 `/bind 用户ID` 恢复。

如果 Telegram 明确报告找不到源消息，或复制相册时跳过了其中的消息，机器人会提示重发并继续队列。相册复制不完整时，会尝试撤回残缺副本并跳过该批的映射写入。网络等可恢复错误会保留原暂存批次，等待后续消息触发重试。网络中断时，Telegram 可能已接收请求，机器人只能报告无法确认送达。

## 命令速查

普通用户可在私聊中使用 `/start` 查看欢迎语，使用 `/help` 查看帮助。`/getid` 在私聊中显示个人 ID，在群里同时显示群 ID。以下管理命令只允许 `ADMIN_IDS` 中的账号执行。

| 管理命令 | 用途 |
| --- | --- |
| `/panel` | 打开管理面板 |
| `/stats` | 查看用户和黑名单统计 |
| `/blacklist` | 分页查看黑名单 |
| `/block 123456789 广告` | 私聊机器人，按用户 ID 临时拉黑，可附原因 |
| `/block 广告` | 在用户话题里**回复一条消息**，永久封禁对应用户。用户信息卡的「封禁」按钮也会永久封禁 |
| `/unblock 123456789` | 解除拉黑或提前解除限流造成的临时限制 |
| `/view_filtered` | 查看拦截记录 |
| `/exempt 123456789 temp 24` | 豁免内容审查 24 小时。用 `permanent` 永久豁免，用 `remove` 取消豁免 |
| `/autoreply` | 管理自动回复。支持 `on`、`off`、`add`、`list`、`edit`、`delete` |
| `/topics 123456789` | 在管理群查看该用户的话题历史，可选择保留或关闭旧话题 |
| `/bind 123456789` | 在目标话题发起绑定确认，恢复或切换该用户的主话题 |

## 更新与备份

| 修改内容 | 何时生效 |
| --- | --- |
| 在 `/panel` 中保存设置 | 后续消息或验证使用新设置，无需重启。设置保存在 SQLite 中，重启后保留 |
| 修改 `.env` 中的 Token、管理员、群 ID、密钥或端口 | 执行 `docker compose up -d --force-recreate` 让容器读取新环境。单独执行 `docker compose restart` 不会更新环境 |
| 修改 Python 代码、依赖或验证网页 | 执行 `docker compose up -d --build` 重新构建并启动 |

`.env` 中的 `VERIFICATION_ENABLED`、`AUTO_UNBLOCK_ENABLED`、`VERIFICATION_TIMEOUT` 和 `MAX_VERIFICATION_ATTEMPTS` 提供验证策略的初始值。保存验证策略后以数据库为准。消息上限和 AI 审查开关也优先使用面板中已设置的值。

默认数据库为 `./data/bot.db`，Compose 将整个 `./data` 挂载到容器的 `/app/data`。升级前请妥善备份 `.env` 和数据库。下面的命令适用于使用仓库默认 Compose 和数据库路径、宿主机已安装 `sqlite3` 的部署。备份放在项目目录外，避免打进镜像。

```bash
backup_dir=$(mktemp -d ../telegram-bot-backup.XXXXXXXX) &&
cp .env "$backup_dir/.env" &&
sqlite3 -readonly data/bot.db ".backup '$backup_dir/bot.db'" &&
sqlite3 -readonly "$backup_dir/bot.db" 'PRAGMA quick_check;' &&
printf '备份目录 %s\n' "$backup_dir"
```

### 首次升级话题管理

首次启动新版时，机器人会自动增量迁移 SQLite。旧库 `users.thread_id` 只有话题 ID。若有与该用户和话题匹配的消息映射，使用映射记载的论坛群。跨群含混或多个用户争用同一话题时，保留旧记录并停用有冲突的路由。

若已核实旧绑定来自同一个原论坛，可在**首次启动新版之前**将 `LEGACY_FORUM_GROUP_ID` 加到 `.env`，填该原管理群的实际负数 ID。此值用于补齐缺少匹配映射、归属唯一且没有别群映射证据的旧绑定。仅凭 `FORUM_GROUP_ID` 不会推断旧话题的归属。未指定原论坛或无法确认时，在管理群用 `/topics 用户ID` 查询，再在核对过的目标话题里用 `/bind 用户ID` 恢复。

迁移成功后，可从环境配置移除 `LEGACY_FORUM_GROUP_ID`。以后修改该值或更换 `FORUM_GROUP_ID` 都不会再次导入。已确立归属的旧群话题留在历史里，新消息按新群绑定处理。

确认备份检查返回 `ok` 后再更新。验证会话和等待转发的消息保存在进程内存中，重启后可能需要用户重新发送。

```bash
git pull --ff-only
docker compose up -d --build
docker compose ps
```

## 本地开发

使用 Python 3.11 或更高版本。按快速部署部分准备 `.env`，在项目根目录执行以下命令。同一个 Bot Token 只能运行一个长轮询实例，开发时建议使用单独的测试机器人。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python bot.py
```

## 常见问题

| 现象 | 检查方法 |
| --- | --- |
| `/getid` 可用，但 `/panel` 没有响应 | 检查群 ID 和管理员 ID 是否都已填写，修改 `.env` 后重建容器 |
| 验证通过后群里没有新话题 | 确认群已开启话题，机器人有管理话题的权限，`FORUM_GROUP_ID` 指向该群 |
| 管理员回复没有到达用户 | 用 `/topics 用户ID` 核对主话题。确认发送者的个人 ID 在 `ADMIN_IDS` 中，且未使用匿名身份 |
| 验证页提示失效或一直加载 | 从最新的私聊按钮重试。核对域名、HTTPS 证书、两条代理路径和 Cloudflare 主机名，确认手机能访问 Telegram 和 Cloudflare 脚本 |

排查时可以在服务器上运行 `docker compose logs --tail=80`。日志可能含有 Bot Token 和用户信息，请先脱敏再分享。不要提交 `.env`、数据库或备份。

## 致谢

本项目基于 [Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot](https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot) 开发，现由本仓库独立维护。

感谢原作者 Sanite&Ava 和上游项目的所有贡献者。你们在双向消息转发、群组话题管理和防骚扰机制上的工作，为本项目打下了基础。

## 许可证

本项目采用 [MIT 许可证](LICENSE)，保留原作者 Sanite&Ava 的版权声明。
