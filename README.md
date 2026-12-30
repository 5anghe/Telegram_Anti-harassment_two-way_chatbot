# Telegram 防骚扰双向聊天机器人

用户私聊机器人，管理员在 Telegram 群组的话题里回复。每位用户在当前管理群使用一个主话题，多位管理员可以在同一个群里接待来信，无需公开个人账号。

机器人支持文字、图片、视频、语音、文件和相册等消息。它会保存两侧的消息对应关系，尽量保留引用回复，并同步 Telegram 允许编辑的内容。

防骚扰功能包括首次人机验证、限流和封禁。管理员可在 Telegram 内管理话题、黑名单和豁免名单，也可接入 AI 内容审查、出题和自动回复。

[快速部署](#快速部署) · [获取 ID](#获取-id) · [更新与备份](#更新与备份) · [修改三项配置](#修改三项配置) · [其他部署方式](#其他部署方式) · [接入 Turnstile](#接入-turnstile) · [接入 AI](#接入-ai) · [管理面板](#管理面板) · [话题管理](#话题管理) · [命令速查](#命令速查) · [常见问题](#常见问题) · [致谢](#致谢)

## 快速部署

在 Linux 上从下面三种方式中选一种。预构建镜像支持 amd64 和 arm64。机器人通过长轮询收消息，同一个 Bot Token 只能运行一个实例。本地题库只需访问 Telegram Bot API，无需域名、公网入站端口或 AI 密钥。已有部署请先查看[迁移](docs/deployment.md#迁移)。

| 想怎么部署 | 推荐入口 | 日后维护 |
| --- | --- | --- |
| 跟着中文菜单填写三项配置 | [交互脚本](#交互脚本) | 用同一个脚本改配置、备份和回滚 |
| 用一个文件保存配置 | [单文件 Compose](#单文件-compose) | 编辑 YAML 后执行 `docker compose up -d` |
| 直接运行 Docker 命令 | [Docker Run](#docker-run) | 保留数据挂载，替换容器 |

### 准备机器人和管理群

1. 在 [@BotFather](https://t.me/BotFather) 发送 `/newbot` 创建机器人，保存 Bot Token。
2. 新建私密超级群并开启「话题」。将机器人设为管理员，授予管理话题和发送消息的权限。删除消息权限可用于撤回转发失败的副本。
3. 准备群的数字 ID 和管理员的个人数字 ID。还不知道 ID 时，按[获取 ID](#获取-id)操作。

管理群成员能看到来信和用户信息卡，请只邀请可信成员。管理员在用户主话题中发送的普通消息会转给该用户，内部讨论请另开话题。

### Docker Run

装好 Docker 后，在新目录启动容器。替换命令中的示例 ID，群 ID 保留负号，多个管理员 ID 用英文逗号分隔。按提示粘贴 Token，输入不会回显，也不会写入常规 Bash 命令历史。

```bash
mkdir -p telegram-chatbot-run/data && cd telegram-chatbot-run
```

```bash
(
  read -rsp 'Bot Token ' bot_token && printf '\n' &&
  docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
    -e BOT_TOKEN="$bot_token" \
    -e ADMIN_IDS="123456789,987654321" \
    -e FORUM_GROUP_ID="-1001234567890" \
    -e ENABLE_AI_FILTER=false \
    --mount "type=bind,source=$PWD/data,target=/app/data" \
    ghcr.io/5anghe/tg-antiharassment-bot:latest
)
```

### 单文件 Compose

装好 Docker Compose v2 后，在新目录保存以下 `docker-compose.yml`。把三项示例值换成实际值，保留引号。

```yaml
services:
  TG-Antiharassment-Bot:
    container_name: TG-Antiharassment-Bot
    image: ghcr.io/5anghe/tg-antiharassment-bot:latest
    restart: unless-stopped
    environment:
      BOT_TOKEN: "替换为机器人的令牌"
      ADMIN_IDS: "123456789,987654321"
      FORUM_GROUP_ID: "-1001234567890"
      ENABLE_AI_FILTER: "false"
    volumes:
      - ./data:/app/data
```

在该目录启动。此文件含 Token，请仅供部署账号读取。

```bash
chmod 600 docker-compose.yml && docker compose up -d
```

Docker Run 和单文件 Compose 都显式关闭 AI 审查，因为代码缺省值为 `true`。已有数据库的审查开关以面板中保存的设置为准。

### 交互脚本

在 Linux 上准备 Bash、Python 3.8+、`curl` 和支持 `config --no-env-resolution` 的 Docker Compose v2。运行脚本后选 `1 安装`，填写 Bot Token、管理员 ID 和群 ID。

```bash
curl -fsSL https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main/tgbot.sh -o tgbot.sh && bash tgbot.sh
```

默认部署在 `$HOME/tg-bot-data`，宿主机使用 `127.0.0.1:8080`。若端口已占用，首次安装前可在运行命令的终端执行 `export TURNSTILE_BIND_PORT=18080`。已有 Docker Run 或单文件 Compose 请继续用原方式维护。

以后在脚本所在目录运行 `bash tgbot.sh` 即可再次进入菜单。选 `2` 更新镜像，选 `7`、`8`、`9` 分别修改 Token、管理员 ID 和管理群 ID。详见[完整菜单、快捷命令及备份回滚](docs/deployment.md#交互脚本)。

### 获取 ID

暂时不知道 ID 时，可先用 Docker Run 或单文件 Compose 将 `ADMIN_IDS` 和 `FORUM_GROUP_ID` 都填为空值 `""`，只填 Token 启动。在管理群发送 `/getid` 获取群 ID 和发送者的个人 ID。其他管理员也可私聊机器人发送 `/getid` 获取自己的 ID。填回 ID 后按[修改三项配置](#修改三项配置)重建。如果是为交互脚本临时启动的容器，记下 ID 后先停止并移除临时容器，再运行脚本安装。

### 启用本地题库并试发消息

1. 新数据库默认只启用 Turnstile。管理员私聊机器人发送 `/panel`，进入「人机验证管理」，开启「本地题库」并关闭「Turnstile」。
2. 用未验证账号私聊机器人。`/start` 会显示欢迎语，发送一条普通消息即可触发验证。
3. 答对后检查管理群是否收到用户信息卡及原消息。管理员用个人账号在主话题回复，确认用户收到消息。

## 更新与备份

更新前[备份 SQLite 和当前配置](docs/deployment.md#备份与回滚)，并记录当前镜像版本或源码提交。沿用原部署目录和 `data` 挂载。

| 部署方式 | 更新方法 |
| --- | --- |
| Docker Run | [拉取镜像后替换容器](docs/deployment.md#更新或替换-docker-run-容器) |
| 单文件 Compose | 在原目录执行 `docker compose up -d --pull always` |
| 交互脚本 | 在菜单选择 `2 更新` |
| 其他方式 | 见[仓库 `.env` Compose](docs/deployment.md#仓库-env-compose)、[源码 Compose](docs/deployment.md#源码-compose)、[Python venv](docs/deployment.md#python-venv)或 [1Panel](docs/deployment.md#1panel) |

首次升级话题管理时，如需继承已核实原论坛的无映射旧绑定，请在首次启动前设置 `LEGACY_FORUM_GROUP_ID`。[首次升级话题管理](docs/deployment.md#首次升级话题管理)

## 修改三项配置

修改 `BOT_TOKEN` 时使用 BotFather 发放的有效令牌。若换用另一个机器人，先把它加到管理群并授予权限。修改 `ADMIN_IDS` 时填写个人数字 ID，用英文逗号分隔。换 `FORUM_GROUP_ID` 前，先在新群开启话题并授予机器人管理权限。新消息将按新群路由，旧群话题保留在历史里。

| 部署方式 | 在哪里改，如何生效 |
| --- | --- |
| Docker Run | [查回原数据目录，用新的 `-e` 参数替换容器](docs/deployment.md#更新或替换-docker-run-容器) |
| 单文件 Compose | 改原 `docker-compose.yml` 的 `environment`，保存后在同一目录执行 `docker compose up -d` |
| 交互脚本 | 菜单 `7 换 BOT_TOKEN`、`8 修改 ADMIN_IDS`、`9 换 FORUM_GROUP_ID` |
| 仓库 `.env` Compose、源码等 | 改原 `.env`，再[按部署方式重载](docs/deployment.md#修改配置后重载) |

## 其他部署方式

- [仓库 `.env` Compose](docs/deployment.md#仓库-env-compose) 分开保存配置和编排，便于接入 Turnstile 或固定镜像版本。单文件 Compose 用户请继续在原文件维护配置。
- [源码 Compose](docs/deployment.md#源码-compose) 可构建本地修改后的代码，也可在无法拉取 GHCR 镜像时使用。
- [Python venv](docs/deployment.md#python-venv) 可在 Linux 手动运行。
- [1Panel](docs/deployment.md#1panel) 可用容器编排管理 GHCR 镜像。
- [可选 Watchtower](watchtower/README.md) 跟踪公开的 `latest`，需要显式启用。
- [指定镜像版本](docs/deployment.md#镜像版本) · [备份与回滚](docs/deployment.md#备份与回滚) · [迁移](docs/deployment.md#迁移) · [GHCR 镜像可见性](docs/deployment.md#ghcr-发布)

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
2. 按自己的部署方式填写以下配置。交互脚本用菜单 `10 配置 Turnstile`，单文件 Compose 将值写到 `environment`，Docker Run 通过 `-e` 或原 `--env-file` 传入，仓库编排和源码部署改 `.env`。网址使用 HTTPS，路径固定为 `/verify`，请省略末尾斜杠、查询参数和片段。Secret Key 只保存在服务端。

```dotenv
TURNSTILE_WEBAPP_URL=https://bot.example.com/verify
TURNSTILE_SITE_KEY=替换为站点密钥
TURNSTILE_SECRET_KEY=替换为服务端密钥
TURNSTILE_BIND_PORT=8080
```

3. 按[部署方式重载配置](docs/deployment.md#修改配置后重载)。仓库 Compose 用 `.env` 中的 `TURNSTILE_BIND_PORT` 设置宿主机回环端口，容器内固定使用 `8080`。单文件 Compose 在 `environment` 加入 `TURNSTILE_BIND_HOST: "0.0.0.0"`，并在 `ports` 加入 `"127.0.0.1:8080:8080"`。用 Docker Run 时按[端口示例](docs/deployment.md#docker-run-使用环境文件与-turnstile)添加参数。用 venv 时，`TURNSTILE_BIND_PORT` 直接设置进程监听端口。若调整宿主机端口，请同步修改下方代理端口。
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

按[部署方式](docs/deployment.md#修改配置后重载)填写所选服务的密钥。使用 Gemini 时填写 `GEMINI_API_KEY`，使用 OpenAI 时填写 `OPENAI_API_KEY`。需要自定义接口地址时，分别设置 `GEMINI_BASE_URL` 或 `OPENAI_BASE_URL`。交互脚本可用菜单 `11 配置 AI 接口`。配置生效后，进入「AI 模型设置」选择提供商和可用模型。新数据库默认选择 Gemini。

三项功能可以独立开关。

- **内容审查** 检查文字、媒体说明、照片和静态贴纸。`.env.example` 为快速部署预设关闭审查。未配置所选提供商的密钥时，消息会跳过 AI 判定。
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


## 本地开发

按 [Python venv](docs/deployment.md#python-venv) 安装依赖，在源码目录用 `.venv/bin/python -m pytest -q` 跑测试。需要连接 Telegram 时，请使用单独的测试机器人。

## 常见问题

| 现象 | 检查方法 |
| --- | --- |
| `/getid` 可用，但 `/panel` 没有响应 | 检查群 ID 和当前账号的管理员 ID，按[部署方式修改配置](#修改三项配置) |
| 验证通过后群里没有新话题 | 确认群已开启话题，机器人有管理话题的权限，`FORUM_GROUP_ID` 指向该群 |
| 管理员回复没有到达用户 | 用 `/topics 用户ID` 核对主话题。确认发送者的个人 ID 在 `ADMIN_IDS` 中，且未使用匿名身份 |
| 验证页提示失效或一直加载 | 从最新的私聊按钮重试。核对域名、HTTPS 证书、两条代理路径和 Cloudflare 主机名，确认手机能访问 Telegram 和 Cloudflare 脚本 |

拉取镜像、长轮询冲突和数据挂载见[常见部署故障](docs/deployment.md#常见部署故障)。分享日志前请移除 Token、密钥和用户信息。

## 致谢

本项目基于 [Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot](https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot) 开发，现由本仓库独立维护。

感谢原作者 Sanite&Ava 和上游项目的所有贡献者。你们在双向消息转发、群组话题管理和防骚扰机制上的工作，为本项目打下了基础。

## 许可证

本项目采用 [MIT 许可证](LICENSE)，保留原作者 Sanite&Ava 的版权声明。
