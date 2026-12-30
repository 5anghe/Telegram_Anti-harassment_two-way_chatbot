#!/usr/bin/env bash
# Python reads the program from fd 3, leaving stdin available for the menu.
if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' '需要 Python 3.8 或更新版本。' >&2
    exit 1
fi
exec python3 /dev/fd/3 "$@" 3<<'PY'
import contextlib
import datetime
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit
import warnings


SERVICE = 'TG-Antiharassment-Bot'
IMAGE_REPO = 'ghcr.io/5anghe/tg-antiharassment-bot'
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
IMAGE_TAG = re.compile(r'[\w][\w.-]{0,127}', re.ASCII)
LOCAL_TAG = re.compile(r'tgbot-local-[0-9a-f]{64}')
COMPOSE_NAMES = ('compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml')
OVERRIDE_NAMES = ('compose.override.yaml', 'compose.override.yml',
                  'docker-compose.override.yaml', 'docker-compose.override.yml')
COMPOSE = f'''services:
  {SERVICE}:
    container_name: {SERVICE}
    image: {IMAGE_REPO}:${{BOT_IMAGE_TAG:-latest}}
    restart: unless-stopped
    env_file:
      - .env
    environment:
      TURNSTILE_BIND_HOST: 0.0.0.0
      TURNSTILE_BIND_PORT: 8080
    ports:
      - "127.0.0.1:${{TURNSTILE_BIND_PORT:-8080}}:8080"
    volumes:
      - ./data:/app/data
'''
ENV_ASSIGNMENT = re.compile(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9.]*)(?:\s*[:=]\s*|\s*$)')
SECRET_KEY = re.compile(r'TOKEN|SECRET|PASS(?:WORD|WD)?|(?:API|ACCESS|PRIVATE|SITE)[_-]?KEY|AUTH|CREDENTIAL', re.I)


class Problem(Exception):
    pass


def run(args, directory, environment):
    try:
        return subprocess.run(args, cwd=directory, env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              encoding='utf-8', errors='replace', check=False)
    except OSError:
        raise Problem('无法执行 Docker 命令。') from None


def json_result(result, message):
    if result.returncode != 0:
        raise Problem(message)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise Problem(message) from None


def present(path):
    return path.exists() or path.is_symlink()


def require_regular(path):
    if path.is_symlink() or not path.is_file():
        raise Problem(f'需要普通文件 {path.name}，请检查文件类型和权限。')


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise Problem(f'需要普通目录 {path.name}。')
    path.chmod(0o700)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, data, mode=0o600, *, new=False):
    if not new and present(path):
        require_regular(path)
    fd, temp_name = tempfile.mkstemp(prefix=f'.{path.name}-', dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if new:
            # A deployer outside the script may have created the file in the meantime.
            os.link(temp, path)
        else:
            os.replace(temp, path)
        sync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def read_env(path):
    require_regular(path)
    try:
        return path.read_bytes().decode('utf-8')
    except UnicodeError:
        raise Problem('.env 必须使用 UTF-8 编码。') from None


def edit_env(original, updates):
    # Keep comments and assignments outside the requested keys, including multiline values.
    bom = '\ufeff' if original.startswith('\ufeff') else ''
    source = original[len(bom):]
    newline = '\r\n' if '\r\n' in source else '\n'
    remaining = dict(updates)
    result = []
    lines = source.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        start = index
        line = lines[index].rstrip('\r\n')
        match = ENV_ASSIGNMENT.match(line)
        index += 1
        if match:
            value = line[match.end():]
            if value.startswith(('"', "'")):
                delimiter = value[0]
                closing = re.compile(r'\\.|[^' + delimiter + r'\\]+|' + delimiter)
                value = value[1:]
                while not any(part.group() == delimiter for part in closing.finditer(value)):
                    if index >= len(lines):
                        raise Problem('.env 有未闭合的引号。')
                    value = lines[index].rstrip('\r\n')
                    index += 1
            key = match.group(1)
            if key in updates:
                if key in remaining:
                    result.append(env_line(key, remaining.pop(key), newline))
                continue
        result.extend(lines[start:index])
    if remaining and result and not result[-1].endswith('\n'):
        result.append(newline)
    result.extend(env_line(key, value, newline) for key, value in remaining.items())
    return bom + ''.join(result)


def env_line(key, value, newline='\n'):
    if any(ord(char) < 32 or ord(char) == 127 or char == '\\' for char in value):
        raise Problem(f'{key} 包含控制字符或反斜杠。')
    escaped = value.replace("'", "\\'")
    return f"{key}='{escaped}'{newline}"


def ask(prompt, *, secret=False):
    if secret and sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            try:
                return getpass.getpass(prompt).strip()
            except getpass.GetPassWarning:
                raise Problem('终端无法关闭输入回显，请换用可交互终端。') from None
    return input(prompt).strip()


def confirm(prompt):
    return ask(f'{prompt} [y/N] ').lower() in ('y', 'yes')


def bot_token():
    value = ask('BOT_TOKEN（输入隐藏）: ', secret=True)
    if not re.fullmatch(r'[1-9][0-9]*:[A-Za-z0-9_-]+', value):
        raise Problem('BOT_TOKEN 格式无效。')
    return value


def admin_ids():
    values = [part.strip() for part in ask('ADMIN_IDS（多个 ID 用逗号分隔）: ').split(',')]
    if not all(re.fullmatch(r'[1-9][0-9]{0,18}', part) and int(part) <= 2**63 - 1
               for part in values):
        raise Problem('ADMIN_IDS 需要一个或多个正整数。')
    return ','.join(values)


def forum_group_id():
    value = ask('FORUM_GROUP_ID（以 -100 开头）: ')
    if not re.fullmatch(r'-100[0-9]{1,16}', value) or int(value) < -(2**63):
        raise Problem('FORUM_GROUP_ID 需要以 -100 开头的论坛群 ID。')
    return value


def validate_url(value, schemes, key):
    try:
        url = urlsplit(value)
        valid = (url.scheme in schemes and url.hostname and url.port != 0
                 and url.username is None and not any(char.isspace() for char in value))
    except ValueError:
        valid = False
    if not valid:
        raise Problem(f'{key} 的地址格式无效。')


class Manager:
    def __init__(self, root):
        self.root = root
        self.env_file = root / '.env'
        self.control = root / '.tgbot'
        self.state_file = self.control / 'images.json'
        self.backups = root / 'backups'
        self.compose_file = None
        self.turnstile_override = None
        # Use the selected Docker context, but take Compose inputs from this deployment.
        self.env = {key: value for key, value in os.environ.items()
                    if key in ('PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'SSH_AUTH_SOCK')
                    or key.startswith(('LC_', 'DOCKER_', 'XDG_'))}

    def docker(self, *args):
        return run(['docker', *args], self.root, self.env)

    def compose(self, *args, tag=None):
        environment = dict(self.env)
        if tag is not None:
            environment['BOT_IMAGE_TAG'] = tag
        return run(['docker', 'compose', '--project-directory', str(self.root),
                    '--env-file', str(self.env_file), '-f', str(self.compose_file), *args],
                   self.root, environment)

    @contextlib.contextmanager
    def lock(self):
        private_dir(self.control)
        fd = os.open(self.control / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Problem('管理锁必须是普通文件。')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem('另一个管理操作正在进行。') from None
            yield
        finally:
            os.close(fd)

    def discover(self):
        candidates = [self.root / name for name in COMPOSE_NAMES if present(self.root / name)]
        overrides = any(present(self.root / name) for name in OVERRIDE_NAMES)
        if len(candidates) != 1 or overrides or not present(self.env_file):
            raise Problem('需要一份标准 GHCR Compose 文件和 .env，且不能有 Compose 覆盖文件。')
        self.compose_file = candidates[0]
        require_regular(self.compose_file)
        require_regular(self.env_file)
        data = self.root / 'data'
        if present(data) and (data.is_symlink() or not data.is_dir()):
            raise Problem('data 必须是部署目录中的普通目录。')

    def model(self):
        self.discover()
        message = 'Compose 配置校验失败，请检查 YAML、.env 和 Docker Compose 版本。'
        config = json_result(self.compose('config', '--no-env-resolution', '--format', 'json'), message)
        try:
            self.validate_compose(config)
            resolved = json_result(self.compose('config', '--format', 'json'), message)
            service = resolved['services'][SERVICE]
            environment = service.get('environment', {})
            if not isinstance(environment, dict):
                raise ValueError
            image = service['image']
            configured = config['services'][SERVICE]
            if image != configured['image']:
                raise ValueError
            probe_tag = 'tgbot-local-' + '0' * 64
            probe = json_result(self.compose('config', '--no-env-resolution', '--format', 'json', tag=probe_tag),
                                message)
            configured['image'] = f'{IMAGE_REPO}:{probe_tag}'
            if probe != config:
                raise Problem('Compose 必须通过 BOT_IMAGE_TAG 选择镜像标签。')
            self.turnstile_override = configured['environment'].get('TURNSTILE_WEBAPP_URL')
            return config['name'], image[len(IMAGE_REPO) + 1:], environment
        except (AttributeError, KeyError, TypeError, ValueError):
            raise Problem('部署与仓库标准 GHCR Compose 不兼容。') from None

    def validate_compose(self, config):
        service = config['services'][SERVICE]
        project = config['name']
        image_prefix = IMAGE_REPO + ':'
        image = service['image']
        if (set(config) - {'name', 'services', 'networks'}
                or set(config['services']) != {SERVICE}
                or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', project)
                or set(service) - {'image', 'container_name', 'restart', 'environment',
                                   'env_file', 'ports', 'volumes', 'networks', 'entrypoint', 'command'}
                or service.get('entrypoint') is not None or service.get('command') is not None
                or service['container_name'] != SERVICE or service['restart'] != 'unless-stopped'
                or not image.startswith(image_prefix) or not IMAGE_TAG.fullmatch(image[len(image_prefix):])
                or LOCAL_TAG.fullmatch(image[len(image_prefix):])
                or service.get('networks', {'default': None}) != {'default': None}):
            raise ValueError
        env = dict(service['environment'])
        if 'TURNSTILE_WEBAPP_URL' in env and not isinstance(env.pop('TURNSTILE_WEBAPP_URL'), str):
            raise ValueError
        if env != {'TURNSTILE_BIND_HOST': '0.0.0.0', 'TURNSTILE_BIND_PORT': '8080'}:
            raise ValueError
        networks = config.get('networks', {'default': {'name': project + '_default'}})
        default = networks['default']
        if (set(networks) != {'default'} or set(default) - {'name', 'ipam'}
                or default['name'] != project + '_default' or default.get('ipam', {})):
            raise ValueError
        env_file, = service['env_file']
        if isinstance(env_file, dict):
            if set(env_file) - {'path', 'required'} or not env_file.get('required', True):
                raise ValueError
            env_file = env_file['path']
        if self.root / env_file != self.env_file:
            raise ValueError
        port, = service['ports']
        if (set(port) - {'mode', 'host_ip', 'target', 'published', 'protocol'}
                or port['host_ip'] != '127.0.0.1' or int(port['target']) != 8080
                or not 1 <= int(port['published']) <= 65535
                or port.get('protocol', 'tcp') != 'tcp' or port.get('mode', 'ingress') != 'ingress'):
            raise ValueError
        volume, = service['volumes']
        if (set(volume) - {'type', 'source', 'target', 'bind', 'read_only'}
                or volume['type'] != 'bind' or self.root / volume['source'] != self.root / 'data'
                or volume['target'] != '/app/data' or volume.get('read_only', False)
                or set(volume.get('bind', {})) - {'create_host_path'}):
            raise ValueError

    def container(self, project=None):
        result = self.docker('container', 'inspect', SERVICE)
        if result.returncode:
            if re.search(r'\bNo such (?:object|container)\b', result.stderr, re.I):
                return None
            raise Problem('无法查询 Docker 容器，请检查 Docker 服务和访问权限。')
        try:
            container, = json_result(result, '无法解析 Docker 容器信息。')
            labels = container['Config'].get('Labels') or {}
            files = labels.get('com.docker.compose.project.config_files', '')
            if (project is None or labels.get('com.docker.compose.project') != project
                    or labels.get('com.docker.compose.service') != SERVICE
                    or labels.get('com.docker.compose.project.working_dir') != str(self.root)
                    or files != str(self.compose_file)):
                raise Problem(f'检测到不属于当前 Compose 部署的同名容器 {SERVICE}。')
            if (not IMAGE_ID.fullmatch(container['Image'])
                    or not re.fullmatch(r'[0-9a-f]{64}', container['Id'])
                    or not isinstance(container['State']['Running'], bool)):
                raise ValueError
            return container
        except (AttributeError, KeyError, TypeError, ValueError):
            raise Problem('无法验证 Docker 容器归属。') from None

    def images(self):
        if not present(self.state_file):
            return {'active': None, 'previous': None}
        require_regular(self.state_file)
        try:
            state = json.loads(self.state_file.read_text(encoding='utf-8'))
            if set(state) != {'active', 'previous'} or any(
                    value is not None and not LOCAL_TAG.fullmatch(value) for value in state.values()):
                raise ValueError
            return state
        except (AttributeError, TypeError, ValueError):
            raise Problem('本地镜像管理记录无效。') from None

    def save_images(self, active, previous):
        state = {'active': active, 'previous': previous}
        atomic_write(self.state_file, (json.dumps(state) + '\n').encode())

    def local_image(self, reference, *, required=True):
        result = self.docker('image', 'inspect', '--format', '{{.Id}}', reference)
        if result.returncode and not required and re.search(r'\bNo such (?:object|image)\b', result.stderr, re.I):
            return None
        image = result.stdout.strip()
        if result.returncode or not IMAGE_ID.fullmatch(image):
            raise Problem('本地镜像不可用，请检查 Docker 镜像。')
        return image

    def keep_image(self, image):
        tag = 'tgbot-local-' + image.split(':', 1)[1]
        if self.docker('image', 'tag', image, f'{IMAGE_REPO}:{tag}').returncode:
            raise Problem('无法保留当前镜像。')
        return tag

    def up(self, project, *, tag=None, running=True, recreate=False, pull_never=False, image=None):
        self.container(project)
        if tag:
            # A hard-coded image reference would silently ignore BOT_IMAGE_TAG.
            effective = json_result(self.compose('config', '--format', 'json', tag=tag),
                                    '无法校验回滚镜像配置。')
            service = effective.get('services', {}).get(SERVICE, {})
            if service.get('image') != f'{IMAGE_REPO}:{tag}':
                raise Problem('Compose 镜像必须通过 BOT_IMAGE_TAG 选择标签。')
            image = self.local_image(f'{IMAGE_REPO}:{tag}')
            if tag != 'tgbot-local-' + image.split(':', 1)[1]:
                raise Problem('本地固定镜像与记录不一致。')
        args = ['up', '--no-deps', '-d' if running else '--no-start']
        if recreate:
            args.append('--force-recreate')
        if pull_never or tag:
            args.extend(['--pull', 'never'])
        if self.compose(*args, SERVICE, tag=tag).returncode:
            raise Problem('部署容器失败，请检查 Docker、端口占用和镜像。')
        container = self.container(project)
        if container is None or container['State']['Running'] != running:
            raise Problem('容器状态与请求不一致。')
        if image and container['Image'] != image:
            raise Problem('容器使用的镜像与请求不一致。')

    def stop(self, container):
        if self.docker('container', 'stop', container['Id']).returncode:
            raise Problem('停止容器失败。')

    def remove(self, container):
        if container['State']['Running']:
            self.stop(container)
        if self.docker('container', 'rm', container['Id']).returncode:
            raise Problem('移除容器失败。')

    def recover_container(self, project, old, old_tag):
        try:
            self.up(project, tag=old_tag, running=old['State']['Running'], recreate=True)
            print('已恢复操作前的容器状态。')
            return True
        except (Problem, OSError):
            print('无法自动恢复操作前的容器状态，请检查 Docker。')
            return False

    def install(self):
        if (any(present(self.root / name) for name in (*COMPOSE_NAMES, *OVERRIDE_NAMES,
                                                      'docker-compose.source.yml', 'data', 'backups'))
                or present(self.env_file) or present(self.state_file)):
            raise Problem('目录已有部署文件或数据，安装已取消。')
        self.container()
        port = os.environ.get('TURNSTILE_BIND_PORT', '8080')
        if not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
            raise Problem('TURNSTILE_BIND_PORT 必须是 1 到 65535 的整数。')
        values = {'BOT_TOKEN': bot_token(), 'ADMIN_IDS': admin_ids(), 'FORUM_GROUP_ID': forum_group_id(),
                  'BOT_IMAGE_TAG': 'latest', 'ENABLE_AI_FILTER': 'false',
                  'TURNSTILE_BIND_PORT': str(int(port))}
        config = ''.join(env_line(key, value) for key, value in values.items()).encode()
        (self.root / 'data').mkdir(mode=0o700)
        atomic_write(self.env_file, config, new=True)
        atomic_write(self.root / 'docker-compose.yml', COMPOSE.encode(), 0o644, new=True)
        project, _, _ = self.model()
        self.container(project)
        self.up(project)
        print('安装完成。请在 /panel 的「人机验证管理」中开启本地题库，或配置 Turnstile。')

    def update(self, model, old):
        project, tag, _ = model
        state = self.images()
        reference = f"{IMAGE_REPO}:{state['active'] or tag}"
        old_id = old['Image'] if old else self.local_image(reference, required=False)
        old_tag = self.keep_image(old_id) if old_id else None
        if self.compose('pull', SERVICE).returncode:
            raise Problem('拉取镜像失败，请检查网络和所选 GHCR 镜像标签。')
        try:
            new_id = self.local_image(f'{IMAGE_REPO}:{tag}')
            if old:
                self.up(project, running=old['State']['Running'], recreate=True, pull_never=True, image=new_id)
            self.save_images(None, old_tag if old_id != new_id else state['previous'])
        except (Problem, OSError, KeyboardInterrupt):
            if old and self.recover_container(project, old, old_tag):
                self.save_images(old_tag, state['previous'])
            raise
        print(f'已更新镜像 {tag}。')

    def rollback(self, model, old):
        project, tag, _ = model
        state = self.images()
        previous = state['previous']
        if not previous:
            raise Problem('暂无可回滚的镜像，请先通过菜单更新镜像。')
        previous_id = self.local_image(f'{IMAGE_REPO}:{previous}')
        if previous != 'tgbot-local-' + previous_id.split(':', 1)[1]:
            raise Problem('本地回滚镜像与记录不一致。')
        if not confirm(f'回滚到本地镜像 {previous_id[7:19]}？'):
            return
        old_id = old['Image'] if old else self.local_image(f"{IMAGE_REPO}:{state['active'] or tag}", required=False)
        old_tag = self.keep_image(old_id) if old_id else None
        try:
            if old:
                self.up(project, tag=previous, running=old['State']['Running'], recreate=True)
            self.save_images(previous, old_tag if old_id != previous_id else None)
        except (Problem, OSError, KeyboardInterrupt):
            if old:
                self.recover_container(project, old, old_tag)
            raise
        print('已回滚镜像。')

    def change_config(self, model, old, updates):
        project, configured_tag, _ = model
        original = read_env(self.env_file)
        updated = edit_env(original, updates)
        active = self.images()['active']
        old_tag = self.keep_image(old['Image']) if old else None
        recreate_started = False
        try:
            atomic_write(self.env_file, updated.encode())
            new_project, new_tag, environment = self.model()
            if ((new_project, new_tag) != (project, configured_tag)
                    or any(environment.get(key) not in (value, value.replace('$', '$$'))
                           for key, value in updates.items())):
                raise Problem('新配置的解析结果与输入不一致。')
            if old:
                current = self.local_image(f'{IMAGE_REPO}:{active or configured_tag}', required=False)
                tag = active if current == old['Image'] else old_tag
                recreate_started = True
                self.up(project, tag=tag, running=old['State']['Running'], recreate=True,
                        pull_never=True, image=old['Image'])
        except (Problem, OSError, KeyboardInterrupt):
            atomic_write(self.env_file, original.encode())
            print('已恢复修改前的 .env。')
            if recreate_started:
                self.recover_container(project, old, old_tag)
            raise
        print('配置已保存。')

    def logs(self, model, container):
        result = self.docker('container', 'logs', '--tail', '100', container['Id'])
        environment = model[2]
        secrets = list(environment.items())
        secrets.extend(tuple(value.split('=', 1)) for value in (container['Config'].get('Env') or []) if '=' in value)
        for output in (result.stdout, result.stderr):
            if output:
                print(redact(output, secrets), end='' if output.endswith('\n') else '\n')
        if result.returncode:
            raise Problem('读取容器日志失败。')

    def database(self, environment):
        inside = Path(environment.get('DATABASE_PATH') or './data/bot.db')
        if not inside.is_absolute():
            inside = Path('/app') / inside
        try:
            relative = inside.relative_to('/app/data')
        except ValueError:
            raise Problem('DATABASE_PATH 必须位于 Compose 挂载的 /app/data 下。') from None
        if not relative.parts or '..' in relative.parts:
            raise Problem('DATABASE_PATH 必须指向 data 下的普通文件。')
        path = self.root / 'data' / relative
        for component in (path, *path.parents):
            if component == self.root:
                break
            if component.is_symlink():
                raise Problem('数据库路径不能包含符号链接。')
        return path

    def snapshot(self, database):
        require_regular(database)
        private_dir(self.backups)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        destination = self.backups / f'bot-{stamp}.db'
        stage = sqlite_snapshot(database, self.backups)
        try:
            os.link(stage, destination)
            sync_directory(self.backups)
        finally:
            stage.unlink(missing_ok=True)
        print(f'已备份到 {destination}')
        return destination

    def restore(self, model, old):
        project, _, environment = model
        database = self.database(environment)
        if not self.backups.is_dir() or self.backups.is_symlink():
            raise Problem('没有可用的数据库备份。')
        snapshots = sorted((path for path in self.backups.glob('bot-*.db')
                            if path.is_file() and not path.is_symlink()), reverse=True)
        if not snapshots:
            raise Problem('没有可用的数据库备份。')
        for number, path in enumerate(snapshots, 1):
            print(f'{number}. {path.name}')
        choice = ask('输入要恢复的备份编号（回车取消）: ')
        if not choice:
            return
        if not re.fullmatch(r'[1-9][0-9]{0,8}', choice) or int(choice) > len(snapshots):
            raise Problem('备份编号无效。')
        source = snapshots[int(choice) - 1]
        if not confirm(f'恢复 {source.name} 并替换当前数据库？'):
            return
        private_dir(self.backups)
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage = sqlite_snapshot(source, database.parent)
        previous = None
        running = old and old['State']['Running']
        stopped = False
        replaced = False
        try:
            if running:
                self.stop(old)
                stopped = True
            if present(database):
                previous = self.snapshot(database)
            clear_sidecars(database)
            os.replace(stage, database)
            replaced = True
            sync_directory(database.parent)
            if running and self.docker('container', 'start', old['Id']).returncode:
                raise Problem('恢复后启动容器失败。')
        except (Problem, OSError, KeyboardInterrupt):
            if replaced:
                current = self.container(project)
                if current and current['State']['Running']:
                    self.stop(current)
                clear_sidecars(database)
                if previous:
                    recovery = sqlite_snapshot(previous, database.parent)
                    try:
                        os.replace(recovery, database)
                    finally:
                        recovery.unlink(missing_ok=True)
                else:
                    database.unlink()
                sync_directory(database.parent)
                print('已恢复操作前的数据库。')
            if stopped and self.docker('container', 'start', old['Id']).returncode:
                print('无法自动重新启动容器，请检查 Docker。')
            raise
        finally:
            stage.unlink(missing_ok=True)
        print('数据库恢复完成。')

    def status(self):
        if not self.root.is_dir():
            return '未安装'
        if not any(present(self.root / name) for name in (*COMPOSE_NAMES, '.env')):
            self.container()
            return '未安装'
        model = self.model()
        container = self.container(model[0])
        active = self.images()['active']
        version = f'配置标签 {model[1]}'
        if active:
            version += f'，已固定回滚镜像 {active[len("tgbot-local-"):][:12]}'
        if not container:
            return f'无容器（{version}）'
        state = container['State']
        status = '重启中' if state.get('Restarting') else ('运行中' if state['Running'] else '已停止')
        revision = (container['Config'].get('Labels') or {}).get('org.opencontainers.image.revision', '')
        if re.fullmatch(r'[a-f0-9]{7,64}', revision):
            version += f'，提交 {revision[:12]}'
        return f"{status}，镜像 {container['Image'][7:19]}（{version}）"

    def dispatch(self, choice):
        if choice == '1':
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not self.root.is_dir():
            raise Problem('请先安装机器人或选择已有部署目录。')
        with self.lock():
            if choice == '1':
                self.install()
                return
            model = self.model()
            project, _, environment = model
            container = self.container(project)
            if choice == '2':
                self.update(model, container)
            elif choice == '3':
                if not container:
                    self.up(project, tag=self.images()['active'])
                elif not container['State']['Running']:
                    if self.docker('container', 'start', container['Id']).returncode:
                        raise Problem('启动容器失败。')
                print('容器已启动。')
            elif choice == '4':
                if container and container['State']['Running']:
                    self.stop(container)
                print('容器已停止。')
            elif choice == '5':
                if container:
                    if self.docker('container', 'restart', container['Id']).returncode:
                        raise Problem('重启容器失败。')
                else:
                    self.up(project, tag=self.images()['active'])
                print('容器已重启。')
            elif choice == '6':
                if not container:
                    raise Problem('没有可查看日志的容器。')
                self.logs(model, container)
            elif choice == '7':
                self.change_config(model, container, {'BOT_TOKEN': bot_token()})
            elif choice == '8':
                self.change_config(model, container, {'ADMIN_IDS': admin_ids()})
            elif choice == '9':
                self.change_config(model, container, {'FORUM_GROUP_ID': forum_group_id()})
            elif choice == '10':
                self.change_config(model, container, turnstile_options(self.turnstile_override))
            elif choice == '11':
                self.change_config(model, container, ai_options())
            elif choice == '12':
                self.snapshot(self.database(environment))
            elif choice == '13':
                self.restore(model, container)
            elif choice == '14':
                self.rollback(model, container)
            elif choice == '15' and container and confirm('移除容器并保留配置、备份和数据？'):
                self.remove(container)
                print('机器人容器已卸载。')
            elif choice == '15' and container is None:
                print('机器人容器已卸载。')


def turnstile_options(override):
    if override is not None:
        print('当前 Compose 固定了 TURNSTILE_WEBAPP_URL。修改地址前请先手动调整 Compose 中的覆盖。')
    url = ask('TURNSTILE_WEBAPP_URL（HTTPS /verify，三项全空则清除配置）: ')
    site_key = ask('TURNSTILE_SITE_KEY: ')
    secret = ask('TURNSTILE_SECRET_KEY（输入隐藏）: ', secret=True)
    if override is not None and override not in (url, url.replace('$', '$$')):
        raise Problem('输入地址与 Compose 的 TURNSTILE_WEBAPP_URL 覆盖值不同，请先手动处理该覆盖。')
    if any((url, site_key, secret)):
        if not all((url, site_key, secret)):
            raise Problem('Turnstile 地址、站点密钥和秘密密钥需要同时填写。')
        validate_url(url, ('https',), 'TURNSTILE_WEBAPP_URL')
        if urlsplit(url).path != '/verify' or '?' in url or '#' in url:
            raise Problem('TURNSTILE_WEBAPP_URL 需要 HTTPS /verify 地址，且不能带查询参数或片段。')
    return {'TURNSTILE_WEBAPP_URL': url, 'TURNSTILE_SITE_KEY': site_key, 'TURNSTILE_SECRET_KEY': secret}


def ai_options():
    changes = {}
    for provider in ('GEMINI', 'OPENAI'):
        key = provider + '_API_KEY'
        url = provider + '_BASE_URL'
        changes[key] = ask(f'{key}（输入隐藏，留空清除）: ', secret=True)
        changes[url] = ask(f'{url}（留空用默认地址）: ')
        if changes[url]:
            validate_url(changes[url], ('http', 'https'), url)
        elif provider == 'OPENAI':
            changes[url] = 'https://api.openai.com/v1'
    enabled = ask('ENABLE_AI_FILTER 初始开关（true/false，回车保留）: ').lower()
    if enabled not in ('', 'true', 'false'):
        raise Problem('初始开关只能输入 true 或 false。')
    if enabled:
        if enabled == 'true' and not any(changes[key] for key in ('GEMINI_API_KEY', 'OPENAI_API_KEY')):
            raise Problem('启用 AI 审查需要至少一个 API 密钥。')
        changes['ENABLE_AI_FILTER'] = enabled
    print('已在 /panel 保存的 AI 审查开关仍由面板管理。')
    return changes


def redact(text, environment):
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)', '', text)
    text = re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', '', text)
    secrets = set()
    ids = set()
    for key, value in environment:
        if value and (SECRET_KEY.search(key) or key.endswith('_BASE_URL')):
            encoded = quote(value, safe='')
            secrets.update((value, encoded, re.sub(r'%[0-9A-F]{2}', lambda match: match[0].lower(), encoded),
                            json.dumps(value)[1:-1]))
        if value and key in ('ADMIN_IDS', 'FORUM_GROUP_ID'):
            ids.update(number.strip() for number in value.split(',') if number.strip())
    if secrets:
        pattern = '|'.join(re.escape(secret) for secret in sorted(secrets, key=len, reverse=True))
        text = re.sub(pattern, '[已隐藏]', text)
    text = re.sub(r'(?i)(?<!\d)\d{4,}(?::|%3a)[\w-]{8,}|\bsk-[\w-]{10,}|\bAIza[\w-]{20,}', '[已隐藏]', text)
    if ids:
        pattern = '|'.join(re.escape(number) for number in sorted(ids, key=len, reverse=True))
        text = re.sub(r'(?<![0-9])(?:' + pattern + r')(?![0-9])', '[已隐藏]', text)
    text = re.sub(r'(?i)(\b(?:Bearer|Basic)\s+)[A-Za-z0-9._~+/=-]+', r'\1[已隐藏]', text)
    text = re.sub(r'''(?ix)
        (\b[A-Z0-9_-]*(?:token|secret(?:[_-]?key)?|api[_-]?key|password)
        ["']?\s*[:=]\s*["']?)[^\s"'&,;<>]+''', r'\1[已隐藏]', text)
    return re.sub(r'(?i)(https?://)[^/\s@]+@', r'\1[已隐藏]@', text)


def sqlite_snapshot(source, directory):
    require_regular(source)
    if not source.stat().st_size:
        raise Problem('SQLite 数据库文件为空。')
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = Path(str(source) + suffix)
        if present(sidecar):
            require_regular(sidecar)
    fd, name = tempfile.mkstemp(prefix='.sqlite-', dir=directory)
    os.close(fd)
    destination = Path(name)
    deadline = time.monotonic() + 60

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise Problem('等待 SQLite 数据库备份超时。')

    try:
        with contextlib.closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as origin:
            with contextlib.closing(sqlite3.connect(destination)) as target:
                origin.backup(target, pages=256, progress=progress)
                target.execute('PRAGMA journal_mode=DELETE').fetchone()
                if target.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise Problem('SQLite quick_check 未通过。')
                application_table = target.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT GLOB 'sqlite_*' LIMIT 1"
                ).fetchone()
                if not application_table:
                    raise Problem('SQLite 数据库没有应用表。')
        with destination.open('rb') as stream:
            os.fsync(stream.fileno())
        return destination
    except (Problem, OSError, sqlite3.Error) as error:
        for suffix in ('', '-wal', '-shm', '-journal'):
            Path(str(destination) + suffix).unlink(missing_ok=True)
        if isinstance(error, sqlite3.Error):
            raise Problem('无法生成 SQLite 快照，请检查数据库文件及权限。') from None
        raise


def clear_sidecars(database):
    sidecars = [Path(str(database) + suffix) for suffix in ('-wal', '-shm', '-journal')]
    for path in sidecars:
        if present(path):
            require_regular(path)
    if database.is_file() and any(present(path) for path in sidecars):
        try:
            with contextlib.closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True)) as connection:
                if connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                    raise Problem('当前数据库仍有连接占用 WAL。')
        except sqlite3.Error:
            raise Problem('无法整理当前数据库的 WAL，请检查权限和其他数据库进程。') from None
    for path in sidecars:
        path.unlink(missing_ok=True)


MENU = '''
1  安装                2  更新                3  启动
4  停止                5  重启                6  查看脱敏日志
7  修改 BOT_TOKEN      8  修改 ADMIN_IDS      9  修改 FORUM_GROUP_ID
10 配置 Turnstile      11 配置 AI 接口        12 备份
13 恢复                14 镜像回滚            15 卸载机器人
0  退出'''


def main():
    if len(sys.argv) > 1:
        print('用法：bash tgbot.sh 或 tgbot（无参数进入中文菜单）。')
        return 0 if sys.argv[1:] in (['-h'], ['--help']) else 2
    if sys.version_info < (3, 8):
        raise Problem('需要 Python 3.8 或更新版本。')
    if not shutil.which('docker'):
        raise Problem('需要 Docker 和 Docker Compose V2。')
    root = Path(os.environ.get('TGBOT_DIR', str(Path.home() / 'tg-bot-data')))
    if not root.is_absolute() or root == Path('/'):
        raise Problem('TGBOT_DIR 必须是绝对部署路径。')
    root = root.resolve()
    if root == Path('/'):
        raise Problem('不能将根目录作为部署目录。')
    probe = run(['docker', 'compose', 'version'], root if root.is_dir() else Path.cwd(), os.environ)
    if probe.returncode:
        raise Problem('需要支持 JSON 配置输出的 Docker Compose V2。')
    manager = Manager(root)
    while True:
        try:
            status = manager.status()
        except (Problem, OSError) as error:
            status = str(error) if isinstance(error, Problem) else '无法读取部署目录。'
        print(f'\n部署目录 {root}\n状态 {status}{MENU}')
        try:
            choice = ask('请选择 [0-15]: ')
            if choice == '0':
                return 0
            if choice not in {str(number) for number in range(1, 16)}:
                print('请输入 0 到 15。')
                continue
            manager.dispatch(choice)
        except EOFError:
            return 0
        except Problem as error:
            print(f'操作失败：{error}')
        except OSError:
            print('操作失败：无法访问部署文件，请检查路径、权限和可用磁盘空间。')


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Problem as error:
        print(f'操作失败：{error}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print('\n已退出。', file=sys.stderr)
        sys.exit(130)
PY
