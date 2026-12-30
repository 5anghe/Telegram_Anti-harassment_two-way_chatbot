# 可选的 Watchtower 自动更新

默认部署使用手动更新。这个覆盖文件固定使用维护中的 [Nicholas Fedor Watchtower 1.27.0](https://github.com/nicholas-fedor/watchtower/releases/tag/v1.27.0) 和其多架构索引摘要。只跟踪名为 `TG-Antiharassment-Bot`、带本覆盖文件标签且使用 `ghcr.io/5anghe/tg-antiharassment-bot:latest` 的容器，每小时检查一次。固定版本、SHA 标签与源码镜像请使用[手动更新](../docs/deployment.md#镜像版本)。

**权限**。挂载 `/var/run/docker.sock` 会把管理 Docker 主机的权限授予 Watchtower。镜像筛选和标签控制更新范围，Docker API 仍可以读取其他容器配置、创建容器和挂载宿主机文件。Watchtower 服务没有 `env_file`，也不直接接收 Bot Token、AI 或 Turnstile 密钥。启用前确认你接受 Docker socket 权限，并先[备份](../docs/deployment.md#备份与回滚)。自动更新会重启机器人并可能触发数据库迁移。

## 启用

从现有 GHCR Compose 的部署目录执行。只下载过基础配置时，下载覆盖文件到 `watchtower/docker-compose.yml`。已有完整源码则使用随仓库提供的覆盖文件。基础文件始终排在 `-f` 参数的首位，文件与 `.env`、`data/` 的相对路径延续原目录。

```bash
mkdir -p watchtower
curl -fsSL https://raw.githubusercontent.com/5anghe/Telegram_Anti-harassment_two-way_chatbot/main/watchtower/docker-compose.yml -o watchtower/docker-compose.yml
```

确认 `.env` 中 `BOT_IMAGE_TAG=latest` 且 GHCR 包已经公开，再用 `--profile autoupdate` 启用自动更新。

```bash
docker compose -f docker-compose.yml -f watchtower/docker-compose.yml --profile autoupdate up -d
docker compose -f docker-compose.yml -f watchtower/docker-compose.yml --profile autoupdate logs --tail=50 watchtower
```

如果旧 Watchtower 也监控这个容器，先用旧编排自己的停止命令停掉该更新任务，避免两个更新器同时操作同一个容器。

## 禁用

仅停止并移除更新器，机器人继续运行。以后可直接用基础 Compose 更新或指定版本。

```bash
docker compose -f docker-compose.yml -f watchtower/docker-compose.yml --profile autoupdate stop watchtower
docker compose -f docker-compose.yml -f watchtower/docker-compose.yml --profile autoupdate rm -f watchtower
```

升级本覆盖文件时，先阅读维护者发行说明，再选用已验证的版本和 digest。当前配置保留旧镜像以便回滚，由运维人员按实际磁盘情况清理。
