# 书伴部署、迁移与恢复

[架构和接口](architecture.md) · [多人版实施记录](../.scratch/multi-user/verification.md)

## 本机一键启动

在 macOS 或 Linux 上，确保 Docker 已运行并且能使用 Docker Compose v2、Python 3 和 npm。把 BGE 权重放到下文第 1 节所列的两个目录。缺少权重时仍能打开阅读器，建库和问答需要补齐权重。在项目根目录运行 `./start`，等终端打印 [本机书架](http://127.0.0.1:8765) 后打开。已有账号直接登录。新账号用 `./start invite` 生成一次性邀请码，注册后在设置中选择平台模型或填写 BYOK 配置。

| 操作 | 命令 |
| --- | --- |
| 首次启动、更新代码后应用改动、停止后重新启动 | `./start` |
| 查看容器状态，初始化任务正常结束会显示 Exited (0) | `./start status` |
| 跟踪日志，按 Ctrl+C 退出查看 | `./start logs` |
| 停止本机服务，保留账号、书籍及数据库 | `./start stop` |

[启动脚本](../start) 使用 [本机 Compose 配置](../deploy/compose.local.yaml)，绑定回环地址，默认项目名为 `shuban-local`。保留 `data/local-run/shuban.env` 和同名项目的数据卷。新安装自动创建独立配置，已有数据库缺少原配置时会停止，避免生成无法解密旧凭据的新密钥。不要把该文件加入版本库。

- 前端源码变化时重新构建页面，浏览器刷新后可见。需要边改边看时，在另外的终端运行 `npm --prefix frontend run dev`，打开 Vite 打印的地址。
- 后端源码只读挂载到容器，重新执行 `./start` 时按源码摘要更新相关容器。脚本会离线检查镜像内的依赖，缺少可用镜像或依赖不匹配时才调用 Docker 构建。首次下载依赖可能需要联网。
- 升级已有数据库时，脚本会先停止本机写入服务，备份数据库和私有原书到 `data/local-run/backup-*/`，再由初始化任务执行迁移。备份失败会中止启动。密钥配置需单独妥善保存。
- 以上步骤仅用于本机 HTTP 和 Docker 私有卷。使用公网 HTTPS 或对象存储时，请按照下文部署和备份。

## 1. 启动一个隔离实例

需要 Docker Compose、Python 3 和两套本地模型权重。仅运行前端和阅读时可以暂时不启动推理服务。正式部署请准备自己的主机、域名、证书和允许使用的模型 API。当前配置默认只监听本机的 8443 端口。

1. 在项目根目录的 `models/bge-m3/` 和 `models/bge-reranker-v2-m3/` 放入完整本地权重及分词配置。模型不随 Git 或镜像分发。容器以 UID 10001 只读访问该目录，请核对目录遍历和文件读取权限。
2. 将证书链和私钥放入独立目录，文件名为 `fullchain.pem`、`privkey.pem`。仅供本机演练时，可以在下方新建目录并生成单日自签证书。浏览器会提示不受信任。公网请使用受信任的正式证书。
3. 在项目根目录执行以下命令。已有证书和环境文件时跳过生成步骤，避免覆盖自己的材料。

```bash
umask 077
mkdir -p deploy/certs
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost -keyout deploy/certs/privkey.pem -out deploy/certs/fullchain.pem
python3 deploy/create_env.py
docker compose --env-file deploy/shuban.env config --quiet
docker compose --env-file deploy/shuban.env build web bge
docker compose --env-file deploy/shuban.env up -d --no-build
docker compose --env-file deploy/shuban.env ps -a
docker compose --env-file deploy/shuban.env exec web python manage.py createsuperuser
docker compose --env-file deploy/shuban.env exec web python manage.py invite
```

`init` 在 PostgreSQL 健康后执行迁移和收集管理站静态资源，正常结束时退出码为 0。其余服务独立运行。仅在提供平台额度时，才需要访问 [本机管理站](https://localhost:8443/admin/) 配置 Provider、平台密钥和 Model。更改平台地址后须重新填写平台密钥。仅使用 BYOK 的实例可跳过创建管理员和配置平台模型，直接通过命令行生成邀请码。

访问 [本机书架](https://localhost:8443/) 使用一次性邀请码注册，邀请码七天内有效。测试不同账号时使用不同浏览器配置文件。读者在「设置 → 费用来源」选择「BYOK · 我的 API Key」，填写公网 HTTPS Base URL、模型 ID 和 API Key，点击「保存并应用」。地址应包含供应商所需的路径前缀（例如 `https://api.example.com/v1`），系统自动追加 `/chat/completions`。「保存并测试」会先保存配置，再发送固定短消息，可能产生费用。测试后点击「应用设置」启用。可保存多组个人配置，更换地址时须重新输入密钥。

从 0002 升级到 0003 时，迁移会保留每份个人密钥的密文和原地址，解除与平台供应商的关联。旧记录没有单独的模型 ID，读者需补填并应用后才能发起新调用。旧版本排队中的个人配置不能自动改用新地址。请先备份数据库，回滚这项迁移需要恢复备份。

### 首次升级到 0004

[0004 迁移](../backend/migrations/0004_execution_and_calls.py) 改变调用表和问答状态约束，必须在维护窗口执行。旧版 Worker 和 Web 无法与新表结构混跑。

1. 先构建前端及新镜像。关闭公网入口和写入，等待在途请求结束，停止所有旧 Web、索引及问答进程和定时任务。按第 5 节备份数据库、原书和密钥，暂不重启旧进程。
2. 运行 `docker compose --env-file deploy/shuban.env run --rm init`。旧轮次默认归入策略 `base` 版本 1，旧调用归入第 1 步。有效的已暂存回答会转移到问答轮次上，仍待重新核对可见性。
3. 用 `docker compose --env-file deploy/shuban.env up -d --no-build web bge index qa` 启动新版服务，核对 `showmigrations shuban`、`queue_status`、历史会话、调用账单和 BGE 健康检查。确认无异常后再启动 `proxy` 开放公网入口。回滚需要恢复迁移前的快照与旧镜像，多条调用记录无法无损地还原为一条。

后续更换策略时先部署支持新旧两版的 Worker，再切换提交端。更换索引或权重时为旧版保留匹配的 Worker 和推理服务，或先排空存量任务。`queue_status` 的 `incompatible` 显示当前代码无法处理的待执行数量。确认没有旧任务再移除旧版本。

## 2. 公网启用条件

- 生成新环境时使用 `python3 deploy/create_env.py --host 自己的域名 --certs 证书目录`。已有实例只修改原配置的 `SHUBAN_HOSTS`、`SHUBAN_CERT_DIR` 和 `SHUBAN_BIND`。配置访问域名、正式证书和防火墙后，才将监听改为 `0.0.0.0:443`。先核对代理和管理站访问范围，再发放邀请。
- 只对外开放 Nginx 的 HTTPS 入口。不要直接暴露 Gunicorn、PostgreSQL、BGE、对象存储或 Vite。正式环境不要设置 `SHUBAN_LOCAL=1`。Nginx 覆写上游协议头，Django 信任这层代理。额外接入负载均衡时相应核对客户端 IP 与限流。
- BYOK 连接从 Web 和问答 Worker 发出，只支持公网 HTTPS。每次检查 DNS 返回的全部地址，直接连接已检查的地址，保留 TLS 主机名校验，不跟随重定向，不使用环境代理。建议同时在部署网络限制对内网及云元数据服务的出站访问。
- 会话 Cookie 和 CSRF Cookie 默认仅通过 HTTPS 发送。默认 HSTS 一天，未强制覆盖子域或申请预加载。仅在确认整个域名体系都支持永久 HTTPS 后再决定这两项。
- 配置文件由运行账户持有，权限 0600，禁止提交或公开发给他人。生产环境可通过受控的部署密钥管理设施注入变量。务必将 `SHUBAN_KEYRING` 与数据库备份分开保存。多个 Fernet 主密钥用逗号隔开，新密钥放首位。在所有历史密文重新加密并验证可读前保留旧密钥。
- 原书默认放在私有 Docker 卷。接入私有 S3 兼容桶时配置 `SHUBAN_BUCKET`、`SHUBAN_S3_ENDPOINT`、`AWS_DEFAULT_REGION` 和受限的存储访问凭据。禁用公开访问，允许受控的读写、列举和回收。在新桶上单独验证上传、读取、备份与恢复。
- 首版默认每账号每天 10 次新增上传、总容量 512 MiB、每天 100 个问题、同时 2 个任务、平台每日 200,000 Token。可在管理站的 Limits 修改。单文件 64 MiB，解压总量 384 MiB，最多 15,000 个条目，解析限时 60 秒。个人密钥测试每天 20 次。上述参数是试运行初值，尚未按生产流量标定。
- 平台按策略最大调用次数预留，每步 32,000 Token，默认最多一步，每次回答请求输出上限 2,048 Token，收到用量后用实际值替换预留。预留是预算估计，不保证每个供应商分词后的精确上限。个人 Key 只记用量，平台扣减恒为零。未返回用量时暂保留预留，按供应商账单核销。

## 3. 日常运维

```bash
docker compose --env-file deploy/shuban.env logs --tail=60 web index qa bge
docker compose --env-file deploy/shuban.env exec web python manage.py queue_status
docker compose --env-file deploy/shuban.env up -d --no-build --scale qa=2
docker compose --env-file deploy/shuban.env exec web python manage.py cleanup_library --days 30
docker compose --env-file deploy/shuban.env exec web python manage.py clearsessions
```

- `queue_status` 输出任务分布、最长排队时长、过期租约、索引块数、近千次完成问答的延迟和未结算数。服务日志可按任务编号或调用编号追踪。分别关注 `http`、`claim`、`index_batch`、`inference`、`answer_error` 和 `answer_complete`。问题、分段原文和密钥不写入这些事件。
- 内网 BGE 的 `GET /healthz` 返回 204 代表调度线程存活，权重在首次请求时加载。模型服务异常时先检查内网推理进程、权重挂载、访问令牌和供应商状态。已提交的章节仍可阅读。修复后在界面重试失败索引。问答显示「结果待核实」时禁止直接重发，核对 Usage 的调用编号、时间、供应商和凭据版本。在确认账单后执行 `python manage.py reconcile 调用UUID --tokens 实际用量`，确认未收费才填 0。该命令不会生成新回答。
- `cleanup_library` 默认只盘点，上面的 30 天是示例。确认保留期和备份后，追加 `--apply` 执行。删除书籍前重新检查所有活跃条目、建库租约和在途调用。已移除条目的费用记录独立保留。定期运行清理和 `clearsessions`，按自己的保留政策安排调度。
- 部署新版本前停止写入并备份。更新前端后运行 `npm --prefix frontend ci`、`npm --prefix frontend run build`。重新构建 web 和 bge 镜像，先运行 `init`。仅在表结构兼容时滚动更新。建库规则或权重变更时同步递增 `CURRENT_INDEX_VERSION`。重新上传同一文件可创建新版本任务。正文坐标不一致时需人工核对。

## 4. 可选的单机书架迁移

默认新账号为空。先通过 SQLite 的备份接口取得一致性副本，尤其要处理仍在使用 WAL 的原库。将副本 `library.sqlite3` 和能找到的原始文件 `epubs/*.epub` 放到一个私有目录。下面的 `/secure/import` 与 `alice` 都是占位值。核实接收账号后才能执行第二条命令。

```bash
docker compose --env-file deploy/shuban.env run --rm --no-deps -v /secure/import:/source:ro web \
  python manage.py import_library /source/library.sqlite3 --epubs /source/epubs
docker compose --env-file deploy/shuban.env run --rm --no-deps -v /secure/import:/source:ro web \
  python manage.py import_library /source/library.sqlite3 --epubs /source/epubs --owner alice --apply
```

逐书核对旧书号、正文摘要、章节数量、段落和已读坐标。只在确认使用相同 BGE-M3 权重后追加 `--trust-bge-m3`，仍会逐块检查版本、坐标、维度与有限性。缺原书时，核对无误可追加 `--allow-text-only` 导入同版正文。这类记录按账号隔离，后续重新解析需补充原件。已存在的条目保留当前进度。每本书独立提交，核验异常会单独报告。不会迁入本机密钥、服务设置和浏览器会话。

## 5. 备份、恢复与回滚

以下示例使用默认私有卷。在维护窗口暂停新请求，等待在途任务结束，再停写。使用独立的受限备份目录，每次生成新的文件名。

```bash
umask 077
mkdir -p backups
stamp=$(date +%Y%m%dT%H%M%S)
docker compose --env-file deploy/shuban.env stop proxy index qa web
docker compose --env-file deploy/shuban.env exec -T db pg_dump -U shuban -Fc shuban > "backups/$stamp.dump"
docker compose --env-file deploy/shuban.env run --rm --no-deps -T web \
  tar -C /srv/data/private -czf - . > "backups/$stamp.tar.gz"
docker compose --env-file deploy/shuban.env start web index qa proxy
```

先在独立 Compose 项目和空卷演练恢复。使用原主密钥、独立数据库密码和不同的本机监听端口。下面以额外环境文件 `deploy/restore.env` 为例。

```bash
docker compose -p restore --env-file deploy/restore.env up -d --wait db
docker compose -p restore --env-file deploy/restore.env exec -T db \
  pg_restore -U shuban --exit-on-error -d shuban < "backups/$stamp.dump"
docker compose -p restore --env-file deploy/restore.env run --rm --no-deps -T web \
  tar -C /srv/data/private -xzf - < "backups/$stamp.tar.gz"
docker compose -p restore --env-file deploy/restore.env up -d --no-build
```

核对原文件 SHA-256、章节数、块数、进度、引用原文和账单。通过受控测试账号核验密钥能解密，不输出明文。对象存储场景改用同一时点的私有桶备份并恢复到独立桶。保留未核实的调用，禁止整批重放生成请求。

发现越权、越界或重复扣费时先关闭代理和相关 Worker，保存当前数据库与原书快照。只回滚到兼容数据库结构的应用版本。首次上线时若没有可用的多人版可回退，保持公网入口关闭并保留两套书库。不要将旧单机 HTTP 服务直接暴露到公网。

## 6. 本地开发和测试

本机开发可使用独立 PostgreSQL 库。先准备 Python 3.12、uv、前端依赖、可创建临时测试库的数据库角色，并设置标准的 `PGHOST`、`PGPORT`、`PGDATABASE`、`PGUSER`、`PGPASSWORD`。在以下命令中使用本地专用的 `SHUBAN_SECRET`、`SHUBAN_KEYRING`、`SHUBAN_BGE_TOKEN`，不要复用正式服务的秘密。Django 不会自动加载单机应用原有的环境文件。

```bash
uv sync --locked
npm --prefix frontend ci
npm --prefix frontend run build
export SHUBAN_LOCAL=1
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py invite
.venv/bin/python manage.py runserver 127.0.0.1:8765
```

在使用相同环境变量的三个独立终端分别运行推理、索引和问答服务。Web 可以直接提供已构建前端。开发热更新使用 `npm --prefix frontend run dev`，Vite 把 API 转发到 8765 端口。

```bash
.venv/bin/python manage.py bge --device cpu
.venv/bin/python manage.py worker index
.venv/bin/python manage.py worker qa
```

运行自动检查。浏览器回归依赖 Playwright CLI 和 Chromium。Django 测试库由测试框架创建与销毁，不要让两个测试进程同时使用相同库名。

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test backend tests
pyright
npm --prefix frontend run typecheck
npm --prefix frontend test
```
