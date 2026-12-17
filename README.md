# aria2-unlock

基于 [aria2](https://github.com/aria2/aria2) 的分段下载版本。本分支合入了官方
[master 的固定提交 9e727358](https://github.com/aria2/aria2/commit/9e7273583f83e881e3ec067b523ba88724088d2f)。
官方最新稳定版为 [1.37.0](https://github.com/aria2/aria2/releases/tag/release-1.37.0)；
此次增量为上游 CI 依赖更新，程序版本号仍为 1.37.0。镜像从当前检出的源码编译，
构建时不下载其他 aria2 分支或预编译程序。

## 确认当前版本

在包含本说明的分支根目录运行。不同分支的容器入口可能不同，请不要将旧分支的配置
与当前版本混用。

```sh
git rev-parse --short HEAD
docker compose --profile rpc config --quiet
```

## Docker：下载一个文件

在仓库根目录执行，下例的 URL 换成你有权下载的文件地址：

```sh
docker build -t aria2-unlock:local .
mkdir -p downloads
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD/downloads,dst=/downloads" \
  aria2-unlock:local -x 4 -s 4 -k 1M 'https://example.org/file.bin'
```

镜像默认以 `10001:10001` 运行，下载目录为 `/downloads`。上面的 `--user`
让宿主机普通用户能直接读写挂载目录。直接传入 URL 是一次性下载，完成后退出；
不会启动 RPC 或自动运行清理、上传脚本。只看版本可运行
`docker run --rm --network none aria2-unlock:local --version`。

## 可选：本机 RPC 服务

以下命令以普通用户执行。首次运行生成密钥，后续启动不要覆盖它。

```sh
mkdir -p downloads
(umask 077; set -C; openssl rand -hex 32 > .aria2-rpc-secret)
export ARIA2_UID="$(id -u)" ARIA2_GID="$(id -g)"
docker compose --profile rpc up -d --build
docker compose --profile rpc ps
# 停止：docker compose --profile rpc down
```

客户端地址为 `http://127.0.0.1:6800/jsonrpc`，密钥为本地
`.aria2-rpc-secret` 内的 64 位十六进制字符串。Compose 仅将端口映射到宿主机回环地址；
容器内部为端口转发而监听各接口，同一容器网络的其他进程也需密钥。不要公开映射端口。
容器以只读根文件系统运行，密钥经只读文件挂载，并在临时文件系统内写入私有配置，
不进入镜像、命令行或环境变量。密钥缺失、格式错误、目录不可写时服务拒绝启动。
每次重新创建容器前，请重新导出 UID 和 GID，或将两者写入本地 `.env`。
迁移旧下载目录时，确认这个 UID 能写目录、能读密钥文件；不要靠放开所有人写权限解决。
若 6800 已被占用，在启动前执行 `export ARIA2_RPC_PORT=16800`，客户端改用
`http://127.0.0.1:16800/jsonrpc`，无需修改 Compose 文件。也可设为 `0`，
启动后用 `docker compose --profile rpc port aria2 6800` 查询 Docker 分配的本地端口。
该示例仅持久化下载目录，不保存 RPC 队列或访问凭据。

## 与标准版及旧分支的区别

- `-x` 是每个下载对单台服务器的连接上限，默认 1，允许大于 16；
  `-s` 控制分段数（默认 32）。两者须为正的 32 位有符号整数，实际并发还取决于文件大小和服务器的 Range 支持。
- `--min-split-size` 下限及默认值为 1 KiB，`--piece-length` 下限为 1 KiB、
  默认 1 MiB。更小的分段不一定更快，请遵守服务方限额。
- 默认关闭文件预分配，缓存 64 MiB；连接超时 10 秒、重试等待 10 秒。
  与旧分支不同，默认最多尝试 5 次，不再无限重试。
- 编译默认值恢复为关闭 RPC、全接口监听和通配跨域。旧配置若显式打开这些选项，
  仍会覆盖默认值；请检查已有配置、轮换旧示例密钥后再迁移。

## 验证

```sh
sh test/docker-smoke.sh
# 已在本地编译 src/aria2c 时：
python3 test/transfer-smoke.py
bash test/cleanup-safety.sh
```

以普通用户运行测试，宿主机需有 Python 3 和 Docker。构建阶段联网安装 Debian 软件包，
下载测试仅在隔离容器的回环接口上运行。测试用非周期文件检查最终镜像实际同时建立
超过 16 条连接、断点续传、SHA-256、宿主机挂载目录读写，以及 RPC 鉴权和任务创建。
CI 在 Linux amd64 和 arm64 上分别运行；`sh test/docker-smoke.sh --compose-localhost`
还会验证默认端口配置，并使用随机分配的本地端口实测 Compose，不占用已有的 6800 服务。
测试阶段的 Python 不进入最终镜像。其他平台的构建方法见
[上游说明](README.rst) 和 [多平台工作流](.github/workflows/release.yml)。
