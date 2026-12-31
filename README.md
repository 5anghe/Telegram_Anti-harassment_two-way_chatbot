# Telegram 防骚扰双向聊天机器人

用户私聊机器人，管理员在 Telegram 私密群里回复。多位管理员可以共同处理私信，无需公开个人账号，也不需要邀请用户进群。

[主要功能](#主要功能) · [快速部署](#快速部署) · [日常管理](#日常管理) · [手动部署](#手动部署) · [修改配置](#修改配置) · [更新机器人](#更新机器人)

## 主要功能

### 双向聊天

用户通过首次验证后，机器人会在管理群为其创建独立话题。此后的私信都发到同一话题，方便管理员查看上下文。双方都能发送文字、图片、语音、视频、文件和相册，也可以引用回复。

> **注意：** 管理员以个人身份在用户的主话题里发言时，即使没有点「回复」，机器人也会把普通消息转给对方。内部讨论请另开话题。

### 编辑记录

**用户编辑消息后，管理群保留原文和历次修改。** 每次修改通过审核后，机器人都会用新版本回复原消息，并按 `[E1]`、`[E2]` 的顺序标注编辑次数。每条消息单独计数。

管理员可以回复任一版本。用户在私聊里看到的是对原消息的回复，不会看到编辑编号。管理员编辑自己的回复时，用户收到的消息会同步更新。

### 防骚扰与自动回复

- **人机验证**：支持本地题库、Cloudflare Turnstile 和 AI 出题，可设置验证顺序。
- **限流与黑名单**：可设置每分钟消息上限，超限后可警告、限时禁言或永久封禁。管理员也可以手动拉黑或解封用户。
- **AI 内容审查与自动回复**：接入 Gemini 或 OpenAI 后，可分别开启内容审查和知识库自动回复。[配置与隐私说明](docs/usage.md#接入-ai)

## 快速部署

首次安装推荐用中文交互脚本。选用本地题库验证，**不需要域名，也不需要 AI 密钥**。想自己管理 Docker 配置，可以选择[手动部署](#手动部署)。

### 准备工作

1. 向 [@BotFather](https://t.me/BotFather) 发送 `/newbot`，创建机器人并保存 Token。
2. 创建 Telegram 私密群，开启「话题」。把机器人设为管理员，授予「管理话题」权限。
3. [获取管理员和管理群 ID](docs/deployment.md#首次部署前获取-id)。机器人已运行时，用个人身份在管理群发送 `/getid` 即可。

| 安装时需要的配置 | 填写说明 |
| --- | --- |
| `BOT_TOKEN` | BotFather 提供的令牌。不要发到群里。 |
| `ADMIN_IDS` | 管理员个人 ID。多人用英文逗号分隔，如 `123456789,987654321`。 |
| `FORUM_GROUP_ID` | 管理群 ID。保留开头的 `-100`，如 `-1001234567890`。 |

### 脚本安装（推荐）

服务器需要能访问 Telegram。以下命令适用于已安装 Docker、Docker Compose v2、Bash、curl 和 Python 3.8+ 的 Linux 系统。

```bash
curl -fsSL https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main/tgbot.sh -o ~/tgbot.sh &&
bash ~/tgbot.sh
```

选择 `1 安装`，按提示输入上面三项。默认安装目录是 `~/tg-bot-data`。若 `8080` 端口已被占用，安装前请先[指定其他端口](docs/deployment.md#交互脚本)。

### 配置首次验证

新安装的机器人默认使用 Cloudflare Turnstile。未[配置验证网页](docs/deployment.md#配置-turnstile)时，管理员可以私聊机器人发送 `/panel`，在「人机验证管理」中先开启「本地题库」，再关闭「Turnstile」。

用户首次发送普通消息时会收到验证提示。`/start` 只显示欢迎语，不触发验证。[首次验证与收发测试](docs/usage.md#首次验证与收发测试)

## 日常管理

管理员私聊机器人发送 `/panel`，可修改欢迎语、验证方式、限流规则和黑名单。保存后立即生效，无需重启。[使用与管理手册](docs/usage.md)

| 想做什么 | 从哪里开始 |
| --- | --- |
| 调整验证顺序、设置自助解封 | [人机验证管理](docs/usage.md#验证顺序和失败处理) |
| 调整发言上限和超限处罚 | `/panel` →「限流处罚设置」。默认每人每分钟 30 条，首次超限警告，继续超限会永久封禁。 |
| 查找用户话题、重新绑定 | 在管理群发送 `/topics 用户ID`，参阅[话题管理](docs/usage.md#话题管理)。 |
| 查看统计、封禁或解封用户 | [管理命令速查](docs/usage.md#命令速查) |
| 面板没响应、收不到回复 | [常见问题](docs/usage.md#常见问题) · [部署故障排查](docs/deployment.md#常见部署故障) |

## 手动部署

**已用脚本安装请跳过本节。** 同一个 Token 只运行一个实例。Docker Compose 和 Docker Run 共用 [`.env` 配置模板](.env.example)，任选一种启动。

在新服务器上执行以下命令。已克隆仓库时，在仓库根目录执行 `cp -n .env.example .env` 即可，跳过下载。

```bash
base=https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main
mkdir -m 700 ~/tg-bot-data && cd ~/tg-bot-data &&
curl -fsSL "$base/docker-compose.yml" -o docker-compose.yml &&
curl -fsSL "$base/.env.example" -o .env
```

执行 `chmod 600 .env && nano .env`，填入[准备工作](#准备工作)中的三项配置，保存后在同一目录启动。

### Docker Compose

```bash
docker compose up -d
docker compose ps
```

### Docker Run

```bash
docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
  --env-file .env \
  -v "$PWD/data:/app/data" \
  ghcr.io/5anghe/tg-antiharassment-bot:latest
```

启动后请[配置首次验证](#配置首次验证)。上述 Docker Run 命令未映射验证网页端口。如需网页验证，请参阅 [Docker Run 配置 Turnstile](docs/deployment.md#docker-run-使用环境文件与-turnstile)。

其他安装方式：[单文件 Compose](docs/deployment.md#单文件-compose) · [1Panel](docs/deployment.md#1panel) · [源码 Compose](docs/deployment.md#源码-compose) · [Python 虚拟环境](docs/deployment.md#python-venv)

## 修改配置

更换机器人 Token、管理员或管理群时，按原安装方式操作。填写 `ADMIN_IDS` 时请保留所有需要继续管理机器人的用户 ID。

| 安装方式 | 如何让新配置生效 |
| --- | --- |
| 交互脚本 | 运行 `bash ~/tgbot.sh`，选 `7` 换 Token、`8` 改管理员或 `9` 换管理群。 |
| 仓库自带的 Compose | 修改原目录中的 `.env`，运行 `docker compose up -d --force-recreate`。 |
| Docker Run | 修改 `.env`，按[重建容器步骤](docs/deployment.md#使用-env-文件重建容器)载入新配置。 |

## 更新机器人

先[备份数据库和配置文件](docs/deployment.md#备份与回滚)，保留原 `.env` 和 `data/` 目录。从不支持 `/topics` 的旧版升级时，请先[核对原管理群 ID](docs/deployment.md#首次升级话题管理)。

- **交互脚本**：运行 `bash ~/tgbot.sh`，选 `12 备份` 保存数据库快照，再选 `2 更新`。配置文件需另行备份。更新脚本本身时，重新[下载脚本](#脚本安装推荐)即可，无需重装。
- **镜像版 Compose**：在原部署目录执行 `docker compose up -d --pull always`。

### Docker Run 更新

以下命令只适用于[上面的 Docker Run 示例](#docker-run)。在原部署目录执行，旧容器会停止并改名，便于回退。如果自定义过端口或挂载，请[保留原参数重建](docs/deployment.md#更新或替换-docker-run-容器)。

```bash
test -f .env && test -d data &&
docker pull ghcr.io/5anghe/tg-antiharassment-bot:latest &&
docker stop TG-Antiharassment-Bot &&
docker rename TG-Antiharassment-Bot "TG-Antiharassment-Bot-$(date +%s)" &&
docker run -d --name TG-Antiharassment-Bot --restart unless-stopped \
  --env-file .env \
  -v "$PWD/data:/app/data" \
  ghcr.io/5anghe/tg-antiharassment-bot:latest
```


[部署与维护手册](docs/deployment.md) · [镜像版本](docs/deployment.md#镜像版本) · [自动更新](docs/deployment.md#自动更新) · [迁移到新服务器](docs/deployment.md#迁移)

## 致谢与许可

本项目基于 [Hamster-Prime 的原项目](https://github.com/Hamster-Prime/Telegram_Anti-harassment_two-way_chatbot) 开发。感谢原作者 Sanite&Ava 和所有贡献者。采用 [MIT 许可证](LICENSE)。
