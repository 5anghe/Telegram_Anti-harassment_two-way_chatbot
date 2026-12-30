# Telegram 防骚扰双向聊天机器人

别人私聊机器人，你在自己的 Telegram 群里回复。对方收到的是机器人发来的消息，你不用公开个人账号。

比如，小王第一次给机器人发来一张截图。等他通过验证，机器人就会在群里给他开一个话题，把截图发进去。你在话题里回一句「再发一下订单号」，小王就能在私聊里收到。下次他再来，消息还会进同一个话题。

你可以自己回复，也可以和几位管理员一起处理。双方都能发文字、图片、语音、视频、文件和相册，支持引用回复，部分消息编辑后也会同步。遇到骚扰，可以在 Telegram 里调整验证方式、限制发言频率或拉黑用户。

[第一次安装](#快速部署) · [直接用 Docker](#直接用-docker-部署) · [改配置](#修改三项配置) · [更新和备份](#更新与备份) · [管理面板](#管理面板) · [话题管理](#话题管理) · [命令速查](#命令速查)

## 快速部署

第一次安装，推荐用[中文菜单](#交互脚本)。选本地题库验证，**不用买域名，也不用申请 AI 密钥**。

你需要一台能访问 Telegram 的 Linux 服务器。脚本会用到 Docker、Docker Compose、Bash、Python 3.8 及以上版本和 `curl`。[查看版本要求](docs/deployment.md#交互脚本)

已经在用旧版？请直接看[更新与备份](#更新与备份)。同一个机器人同时运行两份，会互相抢消息。

### 准备机器人和管理群

1. 在 Telegram 找到 [@BotFather](https://t.me/BotFather)，发送 `/newbot`，按提示创建机器人。保存它发给你的 Token，不要发到群里。
2. 新建一个私密群，打开「话题」。把机器人加进群，设为管理员，允许它发送消息和管理话题。**群成员都能看到用户来信，请只邀请你信任的人。**
3. 安装时还需要两个数字，分别是你的个人 ID 和管理群的 ID。下面的命令能帮你查到。

### 获取 ID

用个人账号在管理群里发 `/getid`，机器人会同时告诉你「用户ID」和「群组ID」。其他管理员可以私聊机器人发 `/getid` 查自己的 ID。刚创建的机器人还不能回复，先按下面的步骤临时启动它。

<details>
<summary>刚建好机器人，还没启动，怎么查 ID？</summary>

在服务器的 Bash 终端运行下面的命令，按提示粘贴 Token，按回车。输入时屏幕上不会显示 Token。这个临时容器只用来查 ID。

```bash
(
  read -rsp 'Bot Token ' BOT_TOKEN && printf '\n' &&
  export BOT_TOKEN &&
  docker run --rm -d --name tgbot-getid \
    -e BOT_TOKEN -e ENABLE_AI_FILTER=false -v /app/data \
    ghcr.io/5anghe/tg-antiharassment-bot:latest
)
```

用个人身份在管理群里发 `/getid`，记下两个数字，群 ID 开头的负号也要保留。然后回到服务器，停掉临时容器，再继续安装。

```bash
docker stop tgbot-getid
```

</details>

### 交互脚本

在服务器上运行这一条命令，下载并打开[管理脚本](tgbot.sh)。

```bash
curl -fsSL https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main/tgbot.sh -o tgbot.sh && bash tgbot.sh
```

选 `1 安装`，按顺序填三项。

| 看到的提示 | 填什么 |
| --- | --- |
| `BOT_TOKEN` | BotFather 发给你的 Token |
| `ADMIN_IDS` | 你的个人数字 ID。多人管理就用英文逗号隔开，例如 `123456789,987654321` |
| `FORUM_GROUP_ID` | 刚才那个管理群的 ID，例如 `-1001234567890` |

默认安装目录是 `$HOME/tg-bot-data`。以后想再打开菜单，回到下载脚本的目录运行 `bash tgbot.sh` 就行。

如果服务器上的 `8080` 已经被占用，先选 `0` 退出，再运行 `TURNSTILE_BIND_PORT=18080 bash tgbot.sh`，选 `1` 安装。[查看脚本要求和完整菜单](docs/deployment.md#交互脚本)

### 试着收发一条消息

**没有配置 Cloudflare？先打开本地题库。** 新安装的机器人默认使用 Cloudflare Turnstile。如果还没[配置验证网页](docs/deployment.md#配置-turnstile)，可以先让用户在聊天里答一道选择题。

1. 用管理员账号私聊机器人，发送 `/panel`。点「人机验证管理」，先打开「本地题库」，再关闭「Turnstile」。
2. 换一个还没通过验证的账号，私聊机器人发一句「你好」。只发 `/start` 会看到欢迎语，发普通消息才会触发验证。
3. 答对后，管理群里应该出现一个新话题，里面有用户信息和刚才那句「你好」。用管理员的个人身份在这个话题里回复，看看对方能不能收到。

> **管理员在用户话题里发的普通消息会直接发给对方。** 内部讨论请另开话题。
>
> **默认每人每分钟最多发 30 条。** 第一次超限会收到警告，继续超限会被永久封禁。想放宽限制，在 `/panel` →「限流处罚设置」里选「仅警告」或限制 5、15、60 分钟。

## 直接用 Docker 部署

已经用脚本装好的话，跳过这一节就行。下面两种方式任选一种，都用这个[公开镜像](https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/pkgs/container/tg-antiharassment-bot)，支持 `amd64` 和 `arm64`。启动后记得[选好验证方式并试发消息](#试着收发一条消息)。

### 单文件 Compose

想把配置放在一个文件里，选这个。在空目录新建 `docker-compose.yml`，把 Token、管理员 ID 和群 ID 换成自己的，保留引号。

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

在同一目录运行下面的命令。这个文件里有 Token，请妥善保管。

```bash
chmod 600 docker-compose.yml && docker compose up -d
```

### Docker Run

不想写配置文件，可以在 Bash 里直接启动。先换掉下面两个示例 ID，运行时再粘贴 Token。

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

### 其他部署方式

[配置单独放在 `.env`](docs/deployment.md#仓库-env-compose) · [用源码构建镜像](docs/deployment.md#源码-compose) · [直接运行 Python](docs/deployment.md#python-venv) · [用 1Panel 管理](docs/deployment.md#1panel) · [用 Watchtower 自动更新](watchtower/README.md)

## 修改三项配置

**改欢迎语、验证方式或限流规则，私聊机器人发 `/panel`，保存就生效，不用重启。**

换 Token、加管理员或换群，需要在服务器上改。按当初的安装方式操作，重建容器时会短暂中断，不用重新构建镜像。

| 当初怎么装的 | 现在怎么改 |
| --- | --- |
| 交互脚本 | 在下载脚本的目录运行 `bash tgbot.sh`。选 `7` 换 Token，选 `8` 改管理员，选 `9` 换群。脚本会保存配置并重建容器 |
| 单文件 Compose | 改 `docker-compose.yml` 里对应的值，保存后运行 `docker compose up -d` |
| Docker Run | [查出原数据目录，换参数重建容器](docs/deployment.md#更新或替换-docker-run-容器)。只运行 `docker restart` 仍然会用旧参数 |
| 仓库自带的 Compose | 改原目录的 `.env`，运行 `docker compose up -d --force-recreate` |

比如，原来的管理员是 `123456789`，现在想再加一个人，就把 `ADMIN_IDS` 填成 `123456789,987654321`。**只填新人的 ID 会把原管理员移出去。**

换群前，先把机器人加到新群，开启话题并授予权限。旧群里的聊天记录不会搬过去。换成另一个机器人时，用户也需要先联系新机器人，它才能给用户发私信。

## 更新与备份

**想保留旧群里的话题？** 如果旧版本还没有 `/topics` 命令，请在第一次启动新版前阅读[如何保留旧话题](docs/deployment.md#首次升级话题管理)。换服务器请看[迁移步骤](docs/deployment.md#迁移)。

更新前先[备份数据库和配置文件](docs/deployment.md#备份与回滚)。保留原来的 `data` 目录，里面有用户、验证记录、黑名单和话题对应关系。换成空目录启动，看起来就会像刚安装一样。

| 安装方式 | 怎么更新 |
| --- | --- |
| 交互脚本 | 运行 `bash tgbot.sh`，选 `12` 备份数据库，选 `2` 更新机器人。配置文件请单独备份。要更新脚本本身，重新下载即可 |
| 镜像版 Compose | 在原目录运行 `docker compose up -d --pull always` |
| Docker Run | 按[更新和回退步骤](docs/deployment.md#更新或替换-docker-run-容器)拉取新镜像，保留旧容器以便回退 |

使用其他方式安装的，可以直接看[源码 Compose](docs/deployment.md#源码-compose)、[Python](docs/deployment.md#python-venv) 或 [1Panel](docs/deployment.md#1panel) 的更新命令。

## 管理面板

管理员私聊机器人发送 `/panel` 就能打开。常用的设置都在这里。

| 想做什么 | 点哪里 |
| --- | --- |
| 改用户发 `/start` 时看到的内容 | 「欢迎语设置」，用 `{name}` 显示用户的名字 |
| 决定新用户怎么验证、临时拉黑后能不能自助解封 | 「人机验证管理」 |
| 改每分钟消息上限，或选择仅警告、临时限制、永久封禁 | 「限流处罚设置」 |
| 查看用户资料、查封禁原因或解封 | 「所有用户信息」或「黑名单管理」 |
| 查看被拦截的消息，让指定用户免审 | 「被过滤消息」和「豁免名单管理」 |
| 选模型、检查垃圾消息、配置知识库 | 「AI 模型设置」「AI 内容审查」「自动回复管理」 |

### 验证顺序和失败处理

本地题库、AI 出题和 Turnstile 可以同时开启，用上下箭头调整先后。**用户只要通过其中一种。** 首次验证和临时拉黑后的自助解封共用这个顺序。

比如，把 Turnstile 放在第一位，本地题库放在第二位。机器人没配密钥，或者连不上 Cloudflare，就会改发选择题。用户没通过验证，或者手机打不开网页时，机器人不会自动换成选择题。

按默认设置，用户有 5 分钟完成验证。连续答错 3 次，要等 5 分钟才能再试。你可以在面板里改这两个数字。

改过验证设置后，旧按钮会失效，让对方重新发一条消息即可。已经通过验证的人不用重来。

临时拉黑的用户可以按提示验证解封，前提是管理员开启了自助解封。永久封禁只能由管理员解除。

### 接入 Turnstile

验证网页已经包含在机器人里。你可以沿用现有网站的域名，只把 `/verify` 和 `/verify/app.js` 交给机器人处理，网站首页照常使用。[按说明配置 Cloudflare 和反向代理](docs/deployment.md#配置-turnstile)后，从 Telegram 私聊里的按钮打开验证页。

### 接入 AI

用脚本安装的，选 `11` 填写 Gemini 或 OpenAI 密钥。其他部署方式请设置 `GEMINI_API_KEY` 或 `OPENAI_API_KEY`，然后[让配置生效](docs/deployment.md#修改配置后重载)。如果要指定接口地址，可以设置 `GEMINI_BASE_URL` 或 `OPENAI_BASE_URL`。

回到「AI 模型设置」，选好服务和模型。默认是 Gemini。下面三项可以分别开关。

- **AI 出题**可以在「人机验证管理」里单独开启。
- **AI 内容审查**可以检查文字、图片说明、照片和静态贴纸。上面的三种安装方式默认关闭审查。
- **自动回复**默认关闭。在「自动回复管理」里添加知识库条目并开启后，机器人会先把用户的文字消息转给管理员，再尝试回答。管理员也能在话题里看到回复。

开启审查或自动回复后，相关消息、图片或知识库内容可能会发给所选的 AI 服务，请留意隐私和费用。

## 话题管理

**同一个人有两个话题，在哪个里回复？** 在其中一个话题里发 `/topics`，机器人会标出当前使用的「主话题」。如果机器人不认识这个话题，改发 `/topics 用户ID`。只有在主话题里回复，用户才能收到。

想换回以前的话题，先核对用户 ID，再到想保留的话题里发送 `/bind 用户ID`。两分钟内点确认就能切换。多余的话题可以在话题历史里关闭，原聊天记录仍会保留。

<details>
<summary>话题被关闭、删除，或者提示「待确认」怎么办？</summary>

- 话题被关闭后，下次收到消息时，机器人会尝试重新打开。
- Telegram 明确告知话题已不存在时，机器人才会新建话题并重发消息。用户的验证状态、黑名单和豁免记录都会保留。
- 如果创建话题时网络超时，群里可能已经有了新话题。为避免重复，机器人会等你确认。先用 `/topics 用户ID` 查记录，再到正确的话题里发 `/bind 用户ID`。确实找不到时，可以手动建一个再绑定。
- Telegram 不提供完整的话题列表。机器人只能显示自己有记录的话题，已属于其他用户的话题不能直接接管。切换后，旧用户卡片上的按钮会失效，请在新话题操作。

</details>

## 命令速查

用户可以私聊发送 `/start` 查看欢迎语，发 `/help` 查看帮助。`/getid` 在私聊里显示个人 ID，在群里还会显示群 ID。以下命令供管理员使用，示例中的 `123456789` 请换成对方的用户 ID。

| 命令 | 用途 |
| --- | --- |
| `/panel` | 打开管理面板 |
| `/stats` | 查看用户和黑名单统计 |
| `/blacklist` | 查看黑名单 |
| `/block 123456789 广告` | 私聊机器人，临时拉黑这个用户，原因可省略 |
| `/block 广告` | 在用户话题里**回复一条消息**，永久封禁这个用户。用户信息卡的「封禁」按钮也是永久封禁 |
| `/unblock 123456789` | 解除拉黑或提前结束限时处罚 |
| `/view_filtered` | 查看被拦截的消息 |
| `/exempt 123456789 temp 24` | 免审 24 小时。把 `temp 24` 换成 `permanent` 可长期免审，换成 `remove` 可取消。免审用户仍需遵守验证和限流规则 |
| `/autoreply` | 管理自动回复，支持 `on`、`off`、`add`、`list`、`edit`、`delete` |
| `/topics 123456789` | 在管理群查看这个用户的话题历史 |
| `/bind 123456789` | 将当前话题设为这个用户的主话题，确认后生效 |

## 常见问题

| 遇到的情况 | 先检查什么 |
| --- | --- |
| `/getid` 有回复，`/panel` 没反应 | 核对 `ADMIN_IDS` 里有你的个人 ID，`FORUM_GROUP_ID` 填了群 ID。改完记得[重建容器](#修改三项配置) |
| 用户能看到欢迎语，发消息却过不了验证 | 没配置 Turnstile 时，先在「人机验证管理」开启本地题库。网页一直加载时，检查[域名和代理设置](docs/deployment.md#在-telegram-里试一次) |
| 用户通过了验证，群里没出现话题 | 看群里是否开启了话题，机器人有没有管理话题的权限，群 ID 是否填对 |
| 我在群里回复了，用户却没收到 | 用 `/topics` 核对主话题。确认你的个人 ID 在 `ADMIN_IDS` 里，关闭匿名管理，用个人身份发消息 |

遇到其他问题，可以看[部署故障排查](docs/deployment.md#常见部署故障)。发日志求助前，请先删掉 Token、密钥和用户信息。

## 本地开发

按 [Python 开发环境](docs/deployment.md#python-venv)安装依赖，在源码目录运行 `.venv/bin/python -m pytest -q`。需要连接 Telegram 时，请用单独的测试机器人。

## 致谢

本项目基于 [Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot](https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot) 开发，现由本仓库独立维护。

感谢原作者 Sanite&Ava 和上游项目的所有贡献者。你们在双向消息转发、群组话题管理和防骚扰机制上的工作，为本项目打下了基础。

## 许可证

本项目采用 [MIT 许可证](LICENSE)，保留原作者 Sanite&Ava 的版权声明。
