# 数据库运维一页纸（doc-parser）

给客户现场运维看的最小手册。所有命令在本机实测过，路径按现场实际修改；**密码不要写进本文或提交到仓库**。

## 1. 前置依赖与版本

| 组件 | 本机实测版本 | 说明 |
|---|---|---|
| Python | 3.11.9 | `python -m venv .venv` 建虚拟环境 |
| MySQL | 8.4.5（ZIP 版） | 服务名 `MySQL`，InnoDB |
| SQLAlchemy | 2.1.9 | ORM + 连接池 |
| FastAPI | 0.165.0 | 接口层 |
| PyMuPDF | 2.1 | PDF 解析 |
| DataGrip | 2024.1.1 | 可选，图形界面查库 |

MySQL 客户端路径：`D:\soft\mysql-8.4.5-winx64\bin\mysql.exe`；备份工具同目录的 `mysqldump.exe`。

## 2. 账号与权限

| 账号 | 库 | 权限 | 理由 |
|---|---|---|---|
| `root` | 全部 | 仅运维使用 | 建库、授权、备份恢复；应用绝不用它连接 |
| `docapp` | `docmeta`（生产） | `SELECT, INSERT, UPDATE, DELETE` | 最小权限：应用账号不能建表/删表/改索引 |
| `docapp` | `docmeta_test`（测试） | 上述 CRUD + `CREATE, DROP, INDEX` | pytest 夹具每个 session 反复 `create_all` / `drop_all`，需要 DDL |

授权示例（root 执行，`<...>` 按现场替换）：

```sql
CREATE DATABASE IF NOT EXISTS docmeta CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS docmeta_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'docapp'@'%' IDENTIFIED BY '<app_password>';
GRANT SELECT, INSERT, UPDATE, DELETE ON docmeta.* TO 'docapp'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, INDEX ON docmeta_test.* TO 'docapp'@'%';
FLUSH PRIVILEGES;
```

应用连接串写在 `config/config.yaml` 的 `database_url`，生产环境改成环境变量注入，不要提交真实密码。

## 3. 初始化

**命令一律在项目根目录用 `python -m scripts.xxx`**：写成 `python scripts\xxx.py` 会报 `No module named 'app'`（Python 提示的 `python -m scripts.xxx.py` 也是错的，模块名不带 `.py`）。

```powershell
python -m scripts.init_db       # 建 document_meta / sync_state，可重复执行
python -m scripts.sync_docs     # 把 data/inbox 的文件登记入库：幂等 + 水位 + 断点
python -m pytest tests -q       # 17 passed in ~2.8s；用 docmeta_test，不碰主库
```

验证建表结果：

```powershell
$env:MYSQL_PWD = "<root_password>"
$mysql = "D:\soft\mysql-8.4.5-winx64\bin\mysql.exe"
& $mysql -u root -h 127.0.0.1 --default-character-set=utf8mb4 docmeta -e "SHOW TABLES; SHOW CREATE TABLE document_meta\G"
```

关键约束：`uk_doc_key(doc_key)` 保证一条业务文件最多一行；`idx_dept_updated(dept_code, updated_at)` 服务于"按部门 + 时间段"查询。造数/压测可用 `python -m scripts.seed_meta` 与 `python -m scripts.bench_query`，实测 10 万行下加索引前后为 37.65ms → 0.86ms（约 44 倍），细节见 `docs/慢查询优化记录.md`。

## 4. 启停与健康检查

```powershell
Get-Service MySQL                  # 查状态；服务名就是 MySQL
Start-Service MySQL                # 启动
Stop-Service MySQL                 # 停止；需要管理员 PowerShell
```

非管理员窗口跑 `Stop-Service` 会报误导性的"找不到服务 MySQL"，先确认 `([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole("Administrators")` 是否为 `True`。

两层健康判断，别混为一谈：

```powershell
curl.exe -s -w "`nHTTP=%{http_code}`n" http://127.0.0.1:8000/health
curl.exe -s -w "`nHTTP=%{http_code}`n" "http://127.0.0.1:8000/api/v1/meta/documents?dept=D001"
```

- `/health` 是 liveness：**不查库**，返回 200 只说明服务进程活着；
- 元数据接口会真查库：库不可用时返回 `503` + `code: DB_UNAVAILABLE` + `request_id`；表结构错误返回 `500` + `code: INTERNAL_ERROR`。

SQL 层最快探活：`SELECT 1;`。完整堆栈只写服务日志，客户端永远拿不到。

## 5. 备份与恢复

PowerShell 没有 `<` 重定向，恢复时用管道喂给 mysql。

```powershell
$env:MYSQL_PWD = "<root_password>"
$mysql  = "D:\soft\mysql-8.4.5-winx64\bin\mysql.exe"
$dump   = "D:\soft\mysql-8.4.5-winx64\bin\mysqldump.exe"
$file   = "C:\backup\docmeta_20261129.sql"

# 备份：--result-file 直接写文件，避免 PowerShell 重定向的编码问题
& $dump -u root -h 127.0.0.1 --default-character-set=utf8mb4 --databases docmeta --result-file=$file

# 恢复（会覆盖现有数据，先确认备份文件可打开）
Get-Content -Raw -Encoding UTF8 $file | & $mysql -u root -h 127.0.0.1 --default-character-set=utf8mb4
```

恢复后跑一次 `SHOW TABLES;` 和元数据接口确认。测试库 `docmeta_test` 由 pytest 夹具重建，不需要备份。

## 6. 常见错误速查

| 报错 | 含义 | 第一反应 |
|---|---|---|
| `2003 Can't connect to MySQL server (10061)` | 服务没起或端口不对 | `Get-Service MySQL`；`Get-NetTCPConnection -LocalPort 3306` |
| `1146 Table 'docmeta.document_meta' doesn't exist` | 表没了 / 用错库 / 表被改名 | `SELECT DATABASE(); SHOW TABLES;`；表结构变更必须走迁移脚本 |
| `1062 Duplicate entry 'x' for key 'document_meta.uk_doc_key'` | 撞唯一键 | 这是幂等的预期错误；写入改成 `ON DUPLICATE KEY UPDATE`，不要靠应用层"先查再插" |
| `1142 CREATE/INDEX command denied` | 账号缺 DDL 权限 | 测试库补 `GRANT CREATE, DROP, INDEX`；生产库**不要**补 |
| `1366 Incorrect string value` | 编码不匹配 | 库、表、连接三处都查 `utf8mb4` |
| `No module named 'app'` | 脚本启动方式错 | 用 `python -m scripts.模块名`，不带 `.py`、不用反斜杠 |
| `curl HTTP=000` | 8000 端口没监听 | 先起 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` |
