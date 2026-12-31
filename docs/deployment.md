# 部署与维护

[快速部署](../README.md#快速部署) · [使用与管理](usage.md) · [更新机器人](../README.md#更新机器人)

脚本、单文件 Compose 和 Docker Run 使用同一个[公开镜像](https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/pkgs/container/tg-antiharassment-bot)，支持 `amd64` 和 `arm64`。安装前请准备好 Bot Token、管理员个人 ID 和管理群 ID。[获取 ID](#获取-id)

- **换一种安装方式**　[Docker Run](#docker-run) · [单文件 Compose](#单文件-compose) · [交互脚本](#交互脚本) · [仓库 `.env` Compose](#仓库-env-compose) · [源码 Compose](#源码-compose) · [Python venv](#python-venv) · [1Panel](#1panel)
- **改设置或更新**　[修改配置后重载](#修改配置后重载) · [配置 Turnstile](#配置-turnstile) · [自动更新](#自动更新) · [镜像版本](#镜像版本) · [发布说明](#ghcr-发布)
- **迁移或恢复**　[备份与回滚](#备份与回滚) · [换服务器](#迁移) · [保留旧话题](#首次升级话题管理) · [常见部署故障](#常见部署故障)

下面的命令在 Linux 上运行。切换安装方式前，先停掉旧机器人。同一个 Token 同时只能有一个机器人收消息，同一份数据库也只给它用。

脚本、单文件 Compose 和 Docker Run 都把服务器上的数据目录挂载到容器的 `/app/data`，数据库默认是里面的 `bot.db`。如果改过 `DATABASE_PATH`，请确保新位置也在挂载目录里。正在进行的验证和还没转发的消息只保存在内存里，重启后可能需要用户重发。

## 获取 ID

机器人启动后，使用个人身份在管理群发送 `/getid`，记录返回的用户 ID 和群组 ID。其他管理员可私聊机器人发送 `/getid` 获取个人 ID。

### 首次部署前获取 ID

在服务器的 Bash 终端启动临时容器。按提示粘贴 Token 并按回车键，输入内容不会回显。已使用该 Token 运行机器人的部署可直接发送 `/getid`，跳过临时容器步骤。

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

## 镜像版本

官方镜像为 `ghcr.io/5anghe/tg-antiharassment-bot`，支持 `linux/amd64` 和 `linux/arm64`。可以在仓库的 Packages 页面查实际发布的标签。

- `latest` 跟随主分支。它会随新发布变化。
- `v1.2.3` 这样的版本号用于选择已发布的版本。
- `sha-<完整提交哈希>` 对应一次发布的提交，适合精确回滚。发布 job 的 Summary 会列出 SHA 标签和镜像索引 digest。

仓库 `.env` Compose 和 1Panel 可在 `.env` 中修改 `BOT_IMAGE_TAG`，再执行 `docker compose up -d --pull always`。如果当前 Shell 导出了同名变量，该值在 Compose 插值时优先，可先执行 `unset BOT_IMAGE_TAG`。单文件 Compose 改 `image:` 的标签，Docker Run 改 `docker run` 最后一项的镜像标签。

### 修改配置后重载

面板里保存的设置会即时生效，并保存在 SQLite 中。验证策略、内容审查和消息上限等环境变量主要用于初始化，已有数据库以面板保存的设置为准。修改 Token、管理员、论坛群或 Turnstile 配置后，按实际部署方式操作。

| 部署方式 | 重载配置 |
| --- | --- |
| 仓库 `.env` Compose / 1Panel | 改原 `.env`，在该编排的目录执行 `docker compose up -d --force-recreate` |
| 单文件 Compose | 改原 `docker-compose.yml` 中的 `environment`，执行 `docker compose up -d` |
| 交互脚本 | 用[对应菜单项](#交互脚本)修改配置 |
| 源码 Compose | 改原 `.env`，执行 `docker compose -f docker-compose.source.yml up -d --force-recreate` |
| Docker Run | [保留原挂载并替换容器](#更新或替换-docker-run-容器) |
| Python venv | 改原 `.env`，停止进程，再从原目录运行 `.venv/bin/python bot.py` |

## Docker Run

以下示例用 `-e` 传入配置。将 `ADMIN_IDS` 和 `FORUM_GROUP_ID` 替换为实际值，运行时输入 Token。使用 `.env` 文件部署可参阅 [Docker Run](../README.md#docker-run)。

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

启动后请[开启验证并试发消息](usage.md#首次验证与收发测试)。要换 Token、管理员或群 ID，请按下面的步骤重建容器。`docker restart` 会继续使用旧配置。

### 使用 .env 文件重建容器

以下步骤适用于 [README 的 Docker Run 示例](../README.md#docker-run)。修改 `.env` 并保存后，在原部署目录重建容器。命令沿用原镜像和数据目录，保留已停止的旧容器。自定义部署须同时保留原端口、环境变量和挂载，详见[替换容器](#更新或替换-docker-run-容器)。

```bash
cd ~/tg-bot-data && test -f .env && test -d data &&
image=$(docker inspect --type container --format '{{.Image}}' TG-Antiharassment-Bot) &&
docker stop TG-Antiharassment-Bot &&
docker rename TG-Antiharassment-Bot "TG-Antiharassment-Bot-$(date +%s)" &&
docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
  --env-file .env -v "$PWD/data:/app/data" "$image"
```

### 更新或替换 Docker Run 容器

先[备份数据库](#备份与回滚)，再查询旧容器的挂载路径。以下命令在同一个 Bash 会话中执行。

```bash
data_dir=$(docker inspect --type container --format '{{range .Mounts}}{{if and (eq .Type "bind") (eq .Destination "/app/data")}}{{.Source}}{{end}}{{end}}' TG-Antiharassment-Bot)
printf '原数据目录 %s\n' "$data_dir"
```

确认显示的是原数据所在目录，默认其中有 `bot.db`。如果路径为空或不是预期目录，先检查原部署的挂载和数据库位置。使用命名卷或其他挂载时，应保留实际的挂载参数。只改三项配置时，取旧容器的镜像 ID。

```bash
image=$(docker inspect --type container --format '{{.Image}}' TG-Antiharassment-Bot)
```

如果是更新镜像，用下列命令替代上一步，拉取成功后再继续。需要固定版本时，替换 `latest` 为已发布的标签。

```bash
image=ghcr.io/5anghe/tg-antiharassment-bot:latest
docker pull "$image"
```

把示例 ID 换成实际值，按提示输入 Token。只改一项时，其余两项继续填原值。以下示例使用本节的 `-e` 参数。如原部署另有端口、环境变量或挂载，也在新命令中保留。旧容器会停止并改名，留作回退。

```bash
(
  name=TG-Antiharassment-Bot
  previous=TG-Antiharassment-Bot-previous
  if [[ -z $data_dir || ! -d $data_dir || -z $image ]]; then
    printf '请先核对数据目录和目标镜像。\n' >&2
    exit 1
  fi
  if docker container inspect "$previous" >/dev/null 2>&1; then
    printf '已存在旧容器 %s，请先确认是否还需保留。\n' "$previous" >&2
    exit 1
  fi
  read -rsp 'Bot Token ' bot_token && printf '\n' &&
  docker stop "$name" && docker rename "$name" "$previous" &&
  docker run -d --name "$name" --restart unless-stopped \
    -e BOT_TOKEN="$bot_token" \
    -e ADMIN_IDS="123456789,987654321" \
    -e FORUM_GROUP_ID="-1001234567890" \
    -e ENABLE_AI_FILTER=false \
    --mount "type=bind,source=$data_dir,target=/app/data" \
    "$image"
)
```

新容器启动后，查看 `docker logs --tail=80 TG-Antiharassment-Bot`，并试发一条消息。需要回退时，先停掉新容器。如果升级改变了数据库，先按[备份与回滚](#备份与回滚)恢复与旧镜像匹配的 SQLite 快照。然后恢复旧容器名称并启动。旧 Token 若已在 BotFather 中作废，仍需为旧镜像配置有效 Token。

```bash
(
  name=TG-Antiharassment-Bot
  previous=TG-Antiharassment-Bot-previous
  docker container inspect "$previous" >/dev/null || exit 1
  if docker container inspect "$name" >/dev/null 2>&1; then
    docker stop "$name" && docker rm "$name" || exit 1
  fi
  docker rename "$previous" "$name" && docker start "$name"
)
```

确认新容器稳定且无需回退后，可用 `docker rm TG-Antiharassment-Bot-previous` 移除已停止的旧容器，宿主机绑定的数据目录会保留。

### Docker Run 使用环境文件与 Turnstile

如需用 `--env-file` 维护配置，从[环境文件示例](../.env.example)创建 `.env` 并填写实际值。保持简单的 `KEY=VALUE` 格式，值两侧不加引号。下面的命令同时示范 Turnstile 的回环端口映射，容器内固定监听 `8080`。启用 Turnstile 还需将相关配置填入 `.env`，并配置 HTTPS 代理。[接入 Turnstile](#配置-turnstile)

```bash
tag=latest
host_port=8080
docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
  --env-file .env \
  -e TURNSTILE_BIND_HOST=0.0.0.0 -e TURNSTILE_BIND_PORT=8080 \
  -p "127.0.0.1:$host_port:8080" \
  --mount "type=bind,source=$PWD/data,target=/app/data" \
  "ghcr.io/5anghe/tg-antiharassment-bot:$tag"
```

启动前确认 `$PWD/data` 已存在。已有容器更改 `.env` 时，按上节保留原挂载并重建，将示例中的四项 `-e` 换成 `--env-file .env`，保留原端口和监听配置。

## 单文件 Compose

在空目录新建 `docker-compose.yml`，将 Token、管理员 ID 和群 ID 替换为实际值，保留引号。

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

启动后请[开启验证并试发消息](usage.md#首次验证与收发测试)。改配置时编辑原文件里的 `environment`，运行 `docker compose up -d`。更新时运行 `docker compose up -d --pull always`。保留原来的容器名和 `./data:/app/data`。

单文件编排直接在 `environment` 维护配置。若自行加了 `env_file`，显式写在 `environment` 的同名变量优先，即使写成了空值。已有 `.env` 编排请继续按下文更新，避免用单文件示例覆盖原编排。启用 Turnstile 可在 `environment` 追加相关变量，并参照[仓库编排](../docker-compose.yml)加入回环端口映射。[接入 Turnstile](#配置-turnstile)

## 交互脚本

按 [脚本安装步骤](../README.md#脚本安装推荐)下载并运行脚本。需要 Linux、Bash、Python 3.8 或更新版本，以及支持 `docker compose config --no-env-resolution --format json` 的 Docker Compose v2。安装时只需输入 Bot Token、管理员 ID 和群 ID。默认部署目录为 `$HOME/tg-bot-data`，可用 `TGBOT_DIR` 指定绝对路径。后续用同一账号和同一目录管理。

```bash
TGBOT_DIR="$HOME/my-tg-bot" bash ~/tgbot.sh
```

标准编排默认绑定宿主机的 `127.0.0.1:8080`，即使尚未启用 Turnstile 也会占用该端口。若已有服务在用 `8080`，可用 `TURNSTILE_BIND_PORT` 指定一个空闲端口，按下例运行脚本，再选 `1 安装`。脚本会把所选端口写入 `.env`，后续运行无需重复传入。配置 HTTPS 反代时使用实际宿主机端口，容器内端口仍为 `8080`。

```bash
TURNSTILE_BIND_PORT=18080 bash ~/tgbot.sh
```

当部署账号有 `/usr/local/bin` 的写权限时，可安装快捷命令。之后用同一账号执行 `tgbot`，自定义目录时继续传入相同的 `TGBOT_DIR`。

```bash
install -m 755 ~/tgbot.sh /usr/local/bin/tgbot && tgbot
```

脚本管理标准 GHCR `.env` 编排。已有 Docker Run 或单文件 `environment` 编排请继续用各自的命令维护。切换到脚本前请先看[迁移](#迁移)。

| 菜单 | 操作 |
| --- | --- |
| `1` | 安装 |
| `2` | 更新 |
| `3` | 启动 |
| `4` | 停止 |
| `5` | 重启 |
| `6` | 查看脱敏日志 |
| `7` | 换 `BOT_TOKEN` |
| `8` | 修改 `ADMIN_IDS` |
| `9` | 换 `FORUM_GROUP_ID` |
| `10` | 配置 Turnstile |
| `11` | 配置 AI 接口 |
| `12` | 备份 |
| `13` | 恢复 |
| `14` | 镜像回滚 |
| `15` | 卸载机器人（保留配置、备份和数据） |
| `0` | 退出 |

### 用菜单维护已有部署

下次运行 `bash ~/tgbot.sh` 或已安装的 `tgbot` 即可查看状态。已有标准 GHCR `.env` 编排时，先确认菜单显示的目录和容器状态，再选择维护操作，无需重新安装。脚本要求 Compose 通过 `BOT_IMAGE_TAG` 选择镜像标签，并使用当前目录的 `.env` 和 `./data`。如果首装因端口占用失败且配置已生成，改 `.env` 中的 `TURNSTILE_BIND_PORT` 后选 `3` 启动。

- **修改配置**。菜单 `7` 至 `11` 写入 `.env`，存在容器时会重建容器并保留原来的运行或停止状态。运行中的机器人会短暂中断。Token 格式正确也可能已过期，修改后请检查菜单 `6` 并向机器人发送 `/getid`。分享日志前仍需检查用户信息和密钥。
- **Turnstile**。菜单 `10` 依次填写 HTTPS `/verify` 地址、站点密钥和秘密密钥，三项留空可清除配置。如果 Compose 的 `environment` 固定了 `TURNSTILE_WEBAPP_URL`，输入的地址必须与之相同。换域名时先调整该覆盖值和反向代理。
- **AI 接口**。菜单 `11` 依次填写 Gemini 密钥和地址、OpenAI 密钥和地址、审查初始开关。密钥留空会清除原值，地址留空会使用默认地址，开关留空保留原值。面板已保存的审查开关继续生效。
- **备份和恢复**。菜单 `12` 将 SQLite 快照保存到 `backups/`。菜单 `13` 选择快照编号，输入 `y` 确认。脚本会先校验快照，替换前备份当前数据库。恢复后，当前数据库会退回快照时的状态。请另外备份 `.env`、编排文件和其他数据文件，并将重要备份复制到其他存储位置。
- **更新和回滚**。菜单 `2` 拉取配置标签对应的机器人镜像，更新脚本本身需重新下载。更新到不同镜像后，菜单 `14` 可切回上一次保留的本地镜像。回滚记录保存在 `.tgbot/`，脚本会在后续启动时沿用该镜像，直到再次更新或回滚。直接运行 Compose 仍会读取 `.env` 里的标签。若旧镜像需要旧版数据库，请先停机并恢复匹配的快照。
- **卸载和重建**。菜单 `15` 需输入 `y` 确认，只移除机器人容器，保留配置、备份和数据。需要恢复运行时选择 `3`。

## 仓库 `.env` Compose

安装 Docker Compose v2 和 curl。以下命令将仓库的 `docker-compose.yml` 和 [`.env.example`](../.env.example) 下载到新目录，并将模板保存为 `.env`。

```bash
base=https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main
mkdir -m 700 ~/tg-bot-data && cd ~/tg-bot-data &&
curl -fsSL "$base/docker-compose.yml" -o docker-compose.yml &&
curl -fsSL "$base/.env.example" -o .env &&
chmod 600 .env && nano .env
```

已克隆仓库的用户可直接在仓库根目录执行以下命令，跳过下载步骤。已有 `.env` 时直接编辑原文件。

```bash
cp -n .env.example .env
chmod 600 .env && nano .env
```

首次部署只需修改 `BOT_TOKEN`、`FORUM_GROUP_ID` 和 `ADMIN_IDS`。[获取管理员和群 ID](#获取-id) 后保存配置。后续更新保留原 `.env`，新增配置可对照最新版 `.env.example` 补充。

```bash
docker compose up -d
docker compose ps
```

以后在同一目录修改 `.env` 后执行 `docker compose up -d --force-recreate`，更新镜像用 `docker compose up -d --pull always`。原编排用 `env_file: .env` 将配置传给容器。之后继续在 `.env` 维护三项值，避免在 `environment` 中写入同名变量覆盖它们。`BOT_IMAGE_TAG` 和 `TURNSTILE_BIND_PORT` 同时用于 Compose 文件插值，若在 Shell 导出了同名变量，插值时优先用 Shell 的值。可按需[固定镜像版本](#镜像版本)或[接入 Turnstile](#配置-turnstile)。

## 源码 Compose

在源码根目录操作。首次部署时创建 `.env`，填写[准备工作](../README.md#准备工作)所列的三项 Telegram 配置。

```bash
git clone https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot.git
cd Telegram_Anti-harassment_two-way_chatbot
umask 077
cp -n .env.example .env
chmod 600 .env
nano .env
```

```bash
docker compose -f docker-compose.source.yml up -d --build
docker compose -f docker-compose.source.yml ps
```

在跟踪 `main` 的源码目录中更新。备份时一并记录 `git rev-parse HEAD` 返回的提交。

```bash
git pull --ff-only && docker compose -f docker-compose.source.yml up -d --build
```

要固定或回滚源码，执行 `git fetch --tags origin`，再执行 `git switch --detach 目标标签或提交`，并重新构建。回到主分支使用 `git switch main`。如果目标提交早于独立源码编排文件，需用该提交原有的源码 Compose 文件。

## Python venv

安装 Git 和 Python 3.11 或更高版本。按[源码准备](#源码-compose)克隆、进入目录并配置 `.env`，再运行以下命令。内置 Turnstile 服务默认监听 `127.0.0.1:8080`。命令前台运行，长期使用可交给进程管理器，并将工作目录设为该源码目录。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bot.py
```

更新时先备份并正常停止旧进程，在 `main` 上快进，再安装依赖和运行。固定版本或回滚用[源码 Compose](#源码-compose)同样的 Git 步骤，并用目标提交的依赖。在依赖发生较大变化时，可为目标版本新建一个虚拟环境。

```bash
git pull --ff-only &&
.venv/bin/python -m pip install -r requirements.txt &&
.venv/bin/python bot.py
```

## 1Panel

1. 在服务器终端执行[仓库 `.env` Compose](#仓库-env-compose)的下载和配置步骤。用 `pwd` 记下部署目录的绝对路径。
2. 在 1Panel 的「容器 → 编排」创建编排，选「路径选择」并指定该目录的 `docker-compose.yml`。确认环境变量栏已从同目录的 `.env` 载入，并保留现有值。核对 `./data` 的持久化路径后启动。
3. 在编排详情检查运行状态与日志。启用 Turnstile 时，用面板管理 HTTPS 反代，按[接入 Turnstile](#配置-turnstile)配置验证接口。OpenResty 如果运行于容器内，使用代理可达的同网络服务地址，容器内的 `127.0.0.1` 指向代理自身。

在编排目录执行 `docker compose up -d --pull always` 可更新镜像。回滚时先设回[已记录的镜像标签](#镜像版本)，再执行同一命令。若 1Panel 的项目名称与目录名不同，在命令中加同样的项目名，例如 `docker compose -p 面板中的编排名 up -d --pull always`。若面板版本没有「路径选择」，可在终端启动原编排，再在 1Panel 查看该项目。始终使用同一项目名与数据目录。

## 配置 Turnstile

机器人内置 Turnstile 验证页面，需配置可从公网访问的 HTTPS 地址。仅使用[本地题库](usage.md#首次验证与收发测试)时可跳过本节。

### 申请密钥

以 `https://www.example.com/verify` 为例，在 [Cloudflare Turnstile 控制台](https://developers.cloudflare.com/turnstile/get-started/widget-management/dashboard/)新建小组件，主机名填写 `www.example.com`。实际配置时，填写与验证地址完全一致的主机名。

保存 Site Key 和 Secret Key。Secret Key 仅用于服务端。验证地址须以 `/verify` 结尾，末尾不加斜杠或查询参数。

### 设置验证地址和密钥

按部署方式选择对应步骤。以下示例使用服务器的 `8080` 端口。

- **交互脚本**里选 `10 配置 Turnstile`，按提示填写验证地址、Site Key 和 Secret Key。脚本会重建容器。如果部署时换过端口，后面的代理地址也要跟着改。
- **仓库 Compose、源码 Compose 或 Python** 用户把下面三项写进 `.env`，再[让配置生效](#修改配置后重载)。需要换端口时，在 `.env` 中设置 `TURNSTILE_BIND_PORT`。用仓库的 Compose 时，这个值只改服务器上的端口，容器内仍用 `8080`。
- **Docker Run** 用户把这三项和原来的 Telegram 配置放进同一个 `.env`，按[示例](#docker-run-使用环境文件与-turnstile)映射端口，再[替换原容器](#更新或替换-docker-run-容器)，沿用原数据目录。

```dotenv
TURNSTILE_WEBAPP_URL=https://www.example.com/verify
TURNSTILE_SITE_KEY=填入站点密钥
TURNSTILE_SECRET_KEY=填入服务端密钥
```

如果用的是[单文件 Compose](#单文件-compose)，在原有的 `environment` 下加四行，再把 `ports` 加在和 `environment` 同一级的位置。其他设置和 `volumes` 保留。保存后，在原目录运行 `docker compose up -d`。

```yaml
    environment:
      # 保留原有的 Token、管理员 ID、群 ID 和 AI 设置，在下面追加
      TURNSTILE_WEBAPP_URL: "https://www.example.com/verify"
      TURNSTILE_SITE_KEY: "填入站点密钥"
      TURNSTILE_SECRET_KEY: "填入服务端密钥"
      TURNSTILE_BIND_HOST: "0.0.0.0"
    ports:
      - "127.0.0.1:8080:8080"
```

### 让网站把验证请求转给机器人

如果 Nginx 或 OpenResty 可以访问同一台服务器的 `127.0.0.1`，在这个网站原有的 HTTPS `server` 块里加下面两条规则。只处理验证页和它的脚本，保留网站首页的配置。如果代理和机器人分别运行在独立网络的容器里，请换成代理能访问的服务地址。

```nginx
location = /verify {
    access_log off;
    proxy_pass http://127.0.0.1:8080;
}

location = /verify/app.js {
    proxy_pass http://127.0.0.1:8080;
}
```

检查配置并重载代理。代理和 CDN 都要保留网址里的查询参数，允许 `GET /verify`、`POST /verify` 和 `GET /verify/app.js`，并对这两条路径关闭缓存。

### 验证测试

管理员私聊机器人发送 `/panel`，打开「人机验证管理」，开启 Turnstile 并移到第一位。可以把本地题库留在第二位备用。

使用未通过验证的账号私聊机器人，发送普通消息并点击最新的验证按钮。验证通过后，检查管理群是否收到消息。直接访问网址只能检查页面连通性，完整验证还需要 Telegram 登录信息和 [Cloudflare Siteverify](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/) 的服务端校验。

如果一直显示「正在加载」，先确认手机能访问 Telegram 和 Cloudflare 的脚本，再检查 HTTPS 证书、允许的主机名、两条代理规则和缓存设置。

## 自动更新

Watchtower 是独立的可选编排，跟踪公开的 `latest` 镜像。确认需要自动更新后再启用。需要在维护时段手动更新或固定版本时，请先停用 Watchtower。[Watchtower 配置和停用](../watchtower/README.md)

## 备份与回滚

升级前记录当前的镜像索引 digest 或完整 SHA 标签，源码部署记录 Git 提交。交互脚本可用菜单 `12 备份` 和 `13 恢复`。手动备份时，在部署目录执行下列命令。此例假定数据库在 `data/bot.db`，宿主机已安装 `sqlite3`。SQLite 的 `.backup` 会生成一致的快照，备份目录应位于部署目录之外并仅由部署账号读取。

仓库编排、源码或使用 `--env-file` 的 Docker Run，备份 `.env`。单文件 Compose 把 `config_file` 改为 `docker-compose.yml`。直接用 `-e` 的 Docker Run 可将 `config_file` 设为空，另行妥善保存原配置和启动参数。若不记得原数据目录，先用[查询挂载的命令](#更新或替换-docker-run-容器)找回，再按实际路径调整数据库文件名。

```bash
config_file=.env
umask 077
backup_dir=$(mktemp -d ../telegram-chatbot-backup.XXXXXXXX) &&
{ [ -z "$config_file" ] || cp "$config_file" "$backup_dir/"; } &&
sqlite3 -readonly data/bot.db ".backup '$backup_dir/bot.db'" &&
sqlite3 -readonly "$backup_dir/bot.db" 'PRAGMA quick_check;' &&
printf '备份目录 %s\n' "$backup_dir"
```

确认输出 `ok`。Compose 可用以下方式查看容器使用的镜像 ID、提交标签和已记录的镜像摘要。使用 Docker Run 时，将首行换成 `container_id=TG-Antiharassment-Bot`。源码镜像以 Git 提交为准。

```bash
container_id=$(docker compose ps -q TG-Antiharassment-Bot)
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
docker image inspect --format '{{json .RepoDigests}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$image_id"
```

恢复时先停用自动更新，再停止机器人。若目标版本可读当前数据库，只需切回已记录的版本。若涉及数据库迁移，请恢复与旧版本匹配的快照。恢复快照会丢失快照之后的写入。先核对所选备份，确认检查结果为 `ok`。

```bash
backup_dir=../替换为记录的备份目录
sqlite3 -readonly "$backup_dir/bot.db" 'PRAGMA quick_check;'
```

确认机器人已停止后，在同一 Bash 会话恢复。`config_file` 使用备份时的值。以下示例先将当前配置复制到一个新目录，再把当前 SQLite 文件移到该目录，最后恢复快照。

```bash
(
  config_file=.env
  umask 077
  test -n "$backup_dir" && test -r "$backup_dir/bot.db" || exit 1
  keep_dir=$(mktemp -d ../telegram-chatbot-before-restore.XXXXXXXX) || exit 1
  if [ -n "$config_file" ]; then
    test -f "$backup_dir/$config_file" && cp "$config_file" "$keep_dir/" || exit 1
  fi
  for file in data/bot.db data/bot.db-wal data/bot.db-shm data/bot.db-journal; do
    if [ -e "$file" ]; then mv -- "$file" "$keep_dir/" || exit 1; fi
  done
  install -m 600 "$backup_dir/bot.db" data/bot.db || exit 1
  if [ -n "$config_file" ]; then
    install -m 600 "$backup_dir/$config_file" "$config_file"
  fi
)
```

按部署方式设回镜像标签或 Git 提交，再启动并检查日志。需要按 digest 部署时，在 Compose 的 `image:` 或 `docker run` 的镜像参数中使用完整引用 `ghcr.io/5anghe/tg-antiharassment-bot@sha256:…`。Docker Run 也可[恢复保留的旧容器](#更新或替换-docker-run-容器)，交互脚本可用菜单 `14 镜像回滚`。

## 迁移

从旧镜像、源码部署或另一台机器迁移时，先记录旧版本和有效的 `DATABASE_PATH`，停止旧实例并备份。将 SQLite 快照放到新部署的数据目录，并按新部署方式填写 Bot Token、管理群和管理员。就地替换旧 Compose 时保留原服务名、容器名、项目名与 `./data`。若由 Docker Run 或另一编排切换，确保旧容器已停止，并释放原容器名，再启动新部署。Turnstile 开启时同步检查 HTTPS 代理、宿主机端口和允许的域名。

### 首次升级话题管理

部分旧数据只记录了话题 ID，不含群 ID。不同群可能存在相同的话题 ID。首次启动时，机器人会根据历史消息确认旧话题所属群，保留归属明确的绑定。

**始终使用同一个管理群时**，先[备份数据库](#备份与回滚)，在首次启动前将 `LEGACY_FORUM_GROUP_ID` 设为原管理群 ID，保留负号。即使部分用户没有历史消息，机器人也可据此确认旧话题所属群。

| 配置方式 | 配置位置 |
| --- | --- |
| `.env` 文件 | 另起一行写 `LEGACY_FORUM_GROUP_ID=-1001234567890` |
| 单文件 Compose | 在 `environment` 下加 `LEGACY_FORUM_GROUP_ID: "-1001234567890"` |
| Docker Run | 在镜像名前加 `-e LEGACY_FORUM_GROUP_ID=-1001234567890` |

把示例数字换成原群的实际 ID。`FORUM_GROUP_ID` 仍然填今后收消息的群。迁移成功后就可以删掉 `LEGACY_FORUM_GROUP_ID`，之后再改它不会重新导入。

**使用过多个群且无法确认旧话题归属时**，留空 `LEGACY_FORUM_GROUP_ID`。群归属不明确或一个话题对应多个用户时，机器人会保留旧记录并暂停向该话题转发。用 `/topics 用户ID` 核对历史和聊天内容，确认后按[话题管理](usage.md#话题管理)步骤重新绑定。

## GHCR 发布

正式仓库的 GitHub Actions 用内置 `GITHUB_TOKEN` 发布。主分支发布 `latest`，推送 `vX.Y.Z` 的版本标签时发布同名镜像标签。两种发布均保留 `sha-<完整提交哈希>`。已发布的同一 SHA 会复用镜像索引。PR 只做 Python 测试与双架构镜像构建。Fork 中运行的工作流也无法向正式仓库镜像写入。

首次成功推送后，包默认是 **Private**。仓库或包的管理员需要在 GitHub 账号的 **Packages → tg-antiharassment-bot → Package settings → Change visibility** 手动设为 **Public**。公开后部署端即可匿名拉取。若包之前已创建且 Actions 推送报权限错，到包的 **Manage Actions access** 检查此仓库是否有写权限，然后重跑失败的工作流。首次 SHA 探测返回 403/404 时，工作流会尝试构建并推送。

发布 job 在登录 GHCR 后验证 SHA 标签与对应的 `latest` 或版本标签指向同一 digest，并检查索引包含 `linux/amd64`、`linux/arm64`。查看该运行的 Summary 可取得 digest。如果构建期间 `main` 已前进，旧运行只保留自己的 SHA 镜像，最新的主分支运行负责更新 `latest`。

## 常见部署故障

- **匿名拉取出现 denied、403 或 not found**。核对镜像名和标签是否已经发布，并检查首次发布后是否手动公开 GHCR 包。
- **出现 no matching manifest**。检查系统是 Linux amd64 或 arm64，并确认当前标签的 manifest 包含该架构。
- **机器人报 Conflict / getUpdates**。停止使用同一 Bot Token 的其他容器或 Python 进程，再检查本实例。
- **更新后出现空数据库**。核对项目的实际目录、绑定挂载、`DATABASE_PATH` 和 `bot.db` 权限。1Panel 或从不同目录运行 Compose 时，尤其要核对是否启动了另一份数据目录。
- **本地验证接口无法访问**。填好 Turnstile 的网址和两把密钥后，机器人才会启动网页服务。按[配置 Turnstile](#配置-turnstile)检查端口、代理规则和域名。
- **查看日志**。用 `docker compose logs --tail=80`、带 `-f docker-compose.source.yml` 的 Compose 命令、`docker logs --tail=80 TG-Antiharassment-Bot`，或 1Panel 日志页。分享前移除 Token、密钥和用户信息。
