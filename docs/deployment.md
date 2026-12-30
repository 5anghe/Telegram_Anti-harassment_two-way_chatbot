# 部署与维护

[GHCR Compose](../README.md#快速部署) · [docker run](#docker-run) · [源码 Compose](#源码-compose) · [Python venv](#python-venv) · [1Panel](#1panel) · [Watchtower](../watchtower/README.md) · [备份与回滚](#备份与回滚) · [迁移](#迁移) · [发布说明](#ghcr-发布)

所有命令都在 Linux 上执行。同一个 Bot Token 只运行一个长轮询实例。切换方案时，先停止旧进程，再启动新实例。存有用户状态的 SQLite 数据库也应只由这一实例使用。

Docker 部署统一在部署目录保留 `.env` 和 `data/`。使用默认 `DATABASE_PATH=./data/bot.db` 时，容器中的 `/app/data/bot.db` 对应宿主机部署目录的 `data/bot.db`。有效的自定义数据库路径也需要在持久化挂载内。验证会话和待转发队列存在内存中，重启后可能要用户重新发送消息。

## 镜像版本

官方镜像为 `ghcr.io/5anghe/tg-antiharassment-bot`，支持 `linux/amd64` 和 `linux/arm64`。可以在仓库的 Packages 页面查实际发布的标签。

- `latest` 跟随主分支。它会随新发布变化。
- `v1.2.3` 这样的版本号用于选择已发布的版本。
- `sha-<完整提交哈希>` 对应一次发布的提交，适合精确回滚。发布 job 的 Summary 会列出 SHA 标签和镜像索引 digest。

GHCR Compose 和 1Panel 在部署目录的 `.env` 中修改 `BOT_IMAGE_TAG`，再执行以下命令。若用 Shell 导出过同名变量，Shell 的值优先，改用 `.env` 前执行 `unset BOT_IMAGE_TAG`。

```bash
docker compose pull && docker compose up -d
```

### 修改配置后重载

面板里保存的设置会即时生效，重启后仍保存在 SQLite 中。`.env` 中的验证策略、内容审查和消息上限主要用于初始化，已有数据库以面板保存的设置为准。修改 Bot Token、论坛群、管理员或 Turnstile 配置后，按实际部署方式重启或重建。

| 部署方式 | 重载配置 |
| --- | --- |
| GHCR Compose / 1Panel | 在该编排的实际目录执行 `docker compose up -d --force-recreate` |
| 源码 Compose | `docker compose -f docker-compose.source.yml up -d --force-recreate` |
| docker run | 停止并移除旧容器，再执行下文的 `docker run` 命令 |
| Python venv | 停止进程，再从原目录启动 `.venv/bin/python bot.py` |

## docker run

准备一个目录。在该目录下载并编辑 `.env`，填写与[快速部署](../README.md#快速部署)相同的 Telegram 配置。`--env-file` 适合使用简单的 `KEY=VALUE` 行，值两侧无需引号。

```bash
mkdir -p telegram-chatbot/data
cd telegram-chatbot
umask 077
curl -fsSL https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main/.env.example -o .env.example
cp -n .env.example .env
chmod 600 .env
nano .env
```

选择 `tag` 及宿主机端口 `host_port`。`docker run` 从命令行的 `tag` 选镜像。容器内 Turnstile 固定监听 8080，宿主机仅绑定回环。

```bash
tag=latest
host_port=8080
docker pull "ghcr.io/5anghe/tg-antiharassment-bot:$tag" &&
docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
  --env-file .env \
  -e TURNSTILE_BIND_HOST=0.0.0.0 -e TURNSTILE_BIND_PORT=8080 \
  -p "127.0.0.1:$host_port:8080" \
  --mount "type=bind,source=$PWD/data,target=/app/data" \
  "ghcr.io/5anghe/tg-antiharassment-bot:$tag"
```

更新或回滚时，先[备份](#备份与回滚)。设置目标 `tag`，先拉取镜像，再停旧容器。然后保留所选标签，在同一目录用原挂载和端口重跑上面的 `docker run` 命令。单独执行 `docker restart` 仍会启动旧容器配置。

```bash
tag=latest
docker pull "ghcr.io/5anghe/tg-antiharassment-bot:$tag" &&
docker stop TG-Antiharassment-Bot && docker rm TG-Antiharassment-Bot
```

## 源码 Compose

在源码根目录操作。首次部署时创建 `.env`，填写[快速部署](../README.md#快速部署)所列的三项 Telegram 配置。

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

1. 在服务器终端执行[快速部署](../README.md#快速部署)的下载和配置步骤。用 `pwd` 记下部署目录的绝对路径。
2. 在 1Panel 的「容器 → 编排」创建编排，选「路径选择」并指定该目录的 `docker-compose.yml`。确认环境变量栏已从同目录的 `.env` 载入，并保留现有值。核对 `./data` 的持久化路径后启动。
3. 在编排详情检查运行状态与日志。启用 Turnstile 时，用面板管理 HTTPS 反代，按[接入 Turnstile](../README.md#接入-turnstile)配置验证接口。OpenResty 如果运行于容器内，使用代理可达的同网络服务地址，容器内的 `127.0.0.1` 指向代理自身。

更新与回滚可在该编排目录执行 `docker compose pull && docker compose up -d`。如果 1Panel 显示的项目名称与目录名不同，命令需使用相同的项目名，例如 `docker compose -p 面板中的编排名 pull`，更新启动也带同样的 `-p`。若版本没有「路径选择」，可在终端用快速部署的原目录启动，再在 1Panel 查看该编排。使用同一份项目与数据目录可以避免创建平行实例。

## 备份与回滚

升级前记录当前的镜像索引 digest 或完整 SHA 标签，源码部署记录 Git 提交。同时备份 `.env` 和 SQLite。以下在部署目录执行，使用默认的数据库路径，宿主机需安装 `sqlite3`。SQLite 的 `.backup` 能生成一致的数据快照。备份目录应位于部署目录之外，并仅由部署账号读取。

```bash
umask 077
backup_dir=$(mktemp -d ../telegram-chatbot-backup.XXXXXXXX) &&
cp .env "$backup_dir/.env" &&
sqlite3 -readonly data/bot.db ".backup '$backup_dir/bot.db'" &&
sqlite3 -readonly "$backup_dir/bot.db" 'PRAGMA quick_check;' &&
printf '备份目录 %s\n' "$backup_dir"
```

确认输出 `ok`。Compose 可用以下方式查看容器使用的镜像 ID、提交标签和已记录的镜像摘要。使用 `docker run` 时，首行的容器 ID 可直接替换为容器名 `TG-Antiharassment-Bot`。源码镜像以 Git 提交为准。

```bash
container_id=$(docker compose ps -q TG-Antiharassment-Bot)
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
docker image inspect --format '{{json .RepoDigests}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$image_id"
```

恢复时先停可选自动更新，再停止机器人。若目标版本可读当前数据库，只需切回已记录的版本。若涉及数据库迁移，请恢复与旧版本匹配的备份，保留升级后的数据库以便核查。恢复快照会丢失备份之后的写入。下例在停止写入后搬走 SQLite 主文件与附属文件，再恢复快照和环境配置。

```bash
backup_dir=../替换为记录的备份目录
sqlite3 -readonly "$backup_dir/bot.db" 'PRAGMA quick_check;'
```

确认快照检查返回 `ok` 且机器人已停止，再运行恢复命令。

```bash
umask 077
keep_dir=$(mktemp -d ../telegram-chatbot-before-restore.XXXXXXXX) &&
cp .env "$keep_dir/.env" || exit 1
for file in data/bot.db data/bot.db-wal data/bot.db-shm data/bot.db-journal; do
  if [ -e "$file" ]; then mv -- "$file" "$keep_dir/" || exit 1; fi
done
install -m 600 "$backup_dir/bot.db" data/bot.db &&
install -m 600 "$backup_dir/.env" .env
```

在 `.env` 设回已记录的 `BOT_IMAGE_TAG`，或按对应部署方式指定 Docker 标签或 Git 提交，再启动并检查日志。需要按 digest 部署时，可以把镜像完整引用设为 `ghcr.io/5anghe/tg-antiharassment-bot@sha256:…`，在 Compose 的 `image:` 或 `docker run` 的镜像参数中使用。

## 迁移

从旧镜像、源码部署或另一台机器迁移时，先记录旧版本和有效的 `DATABASE_PATH`，停止旧实例并备份，把 `.env` 和 SQLite 快照放到新部署目录。保持 Bot Token、管理群、管理员与数据挂载相匹配。就地替换旧 Compose 时保留原服务名、容器名、项目名与 `./data`。若原机器人由 `docker run` 或另一编排启动，停止并移除旧容器后再启动新的编排。Turnstile 开启时同步检查 HTTPS 代理、宿主机端口和允许的域名。

### 首次升级话题管理

首次启动新版时，机器人会自动增量迁移 SQLite。旧库 `users.thread_id` 只有话题 ID。若有与该用户和话题匹配的消息映射，使用映射记载的论坛群。跨群含混或多个用户争用同一话题时，保留旧记录并停用有冲突的路由。

若已核实旧绑定来自同一个原论坛，在**首次启动新版之前**将 `LEGACY_FORUM_GROUP_ID` 加到 `.env`，填原管理群的实际负数 ID。此值用于补齐缺少匹配映射、归属唯一且没有别群映射证据的旧绑定。仅设置 `FORUM_GROUP_ID` 时，缺少可靠群归属的旧记录需要管理员用 `/topics 用户ID` 查询，并在核对过的目标话题里用 `/bind 用户ID` 恢复。

迁移成功后可移除 `LEGACY_FORUM_GROUP_ID`。以后修改该值或换群都不会重新导入。已确立归属的旧群话题留在历史里，新消息按新群绑定处理。

## GHCR 发布

正式仓库的 GitHub Actions 用内置 `GITHUB_TOKEN` 发布。主分支发布 `latest`，推送 `vX.Y.Z` 的版本标签时发布同名镜像标签。两种发布均保留 `sha-<完整提交哈希>`。已发布的同一 SHA 会复用镜像索引。PR 只做 Python 测试与双架构镜像构建。Fork 中运行的工作流也无法向正式仓库镜像写入。

首次成功推送后，包默认是 **Private**。仓库或包的管理员需要在 GitHub 账号的 **Packages → tg-antiharassment-bot → Package settings → Change visibility** 手动设为 **Public**。公开后部署端即可匿名拉取。若包之前已创建且 Actions 推送报权限错，到包的 **Manage Actions access** 检查此仓库是否有写权限，然后重跑失败的工作流。首次 SHA 探测返回 403/404 时，工作流会尝试构建并推送。

发布 job 在登录 GHCR 后验证 SHA 标签与对应的 `latest` 或版本标签指向同一 digest，并检查索引包含 `linux/amd64`、`linux/arm64`。查看该运行的 Summary 可取得 digest。如果构建期间 `main` 已前进，旧运行只保留自己的 SHA 镜像，最新的主分支运行负责更新 `latest`。

## 常见部署故障

- **匿名拉取出现 denied、403 或 not found**。核对镜像名和标签是否已经发布，并检查首次发布后是否手动公开 GHCR 包。
- **出现 no matching manifest**。检查系统是 Linux amd64 或 arm64，并确认当前标签的 manifest 包含该架构。
- **机器人报 Conflict / getUpdates**。停止使用同一 Bot Token 的其他容器或 Python 进程，再检查本实例。
- **更新后出现空数据库**。核对项目的实际目录、绑定挂载、`DATABASE_PATH` 和 `bot.db` 权限。1Panel 或从不同目录运行 Compose 时，尤其要核对是否启动了另一份数据目录。
- **本地验证接口无法访问**。Turnstile 完整配置后才会启动网页服务。检查 `127.0.0.1` 上使用的宿主机端口、反代和两条验证路径。[接入 Turnstile](../README.md#接入-turnstile)
- **查看日志**。用 `docker compose logs --tail=80`、带 `-f docker-compose.source.yml` 的 Compose 命令、`docker logs --tail=80 TG-Antiharassment-Bot`，或 1Panel 日志页。分享前移除 Token、密钥和用户信息。
