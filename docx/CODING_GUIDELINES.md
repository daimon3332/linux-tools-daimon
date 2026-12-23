# linux-tools-daimon 编码规范

修改脚本前先读本文。

## 1. 原则与检查

- 先看当前实现再改；只改用户要求的点，不做无关重构。
- 不能因为命令执行过就提示成功，必须验证实际结果。
- 系统信息查询和菜单展示只读，不安装软件、不启动服务、不改配置。
- 提交前检查：`bash -n` 相关脚本 → `python scripts/build-runtime.py` 重新生成 `runtime.json` → 相关测试 → `git diff --check`。
- 每次推送到 `master` 都更新 `scripts/lib/globals.sh` 的 `sh_v`：新增功能升次版本号，只修复问题升修订号。

## 2. 代码结构

- `scripts/NN-*.sh` 对应一级菜单 NN；`scripts/main.sh` 是主菜单和 `d` 快捷命令；`scripts/lib` 是共享函数；`scripts/network` 是调优组件。新函数放到所属模块，不建杂项文件。
- 删除功能时，同时删除不再被引用的函数和测试。
- 入口 `linux-toolbox.sh` 只负责引导，完整版本由 `scripts/lib/package.py` 安装；更新成功后 `exec d` 进入新版本。
- 目标环境是 Ubuntu / Debian + Bash；已有的 Zsh 和其他发行版兼容代码保留，新功能不强制兼容。

## 3. 菜单

- 菜单编号保持稳定，新功能放进已有分类。
- `0` 只返回上一级；返回和取消不触发 `break_end`。
- 执行真实操作后用 `break_end` 暂停，否则结果会被清屏。`break_end` 前不能有覆盖返回值的语句；按条件暂停用 `break_end_unless`。
- 操作失败必须输出原因，并返回菜单，不能 `exit` 整个工具箱。Nginx 菜单在 `set -e` 下运行，操作统一经 `nginx_menu_run` 调用。
- 编号输入先校验为有效的单个数字，再传给 `sed`、数组等。
- “全部安装 / 全部卸载”预填所有编号，让用户删减。

## 4. 地区与下载

- 只按 `ipinfo.io` 的 `country` 判断：`CN` 走国内源，其他（含 `HK`）走国外源。DNS、Docker、GitHub 下载、starship 都遵守。
- 国内 GitHub 代理顺序：`ghfast.top` → `ghproxy.net` → `testingcf.jsdelivr.net` → 直连。代理不转发 REST API 和 `github.com/<用户>.keys`。
- 普通文件用 `daimon_download_to`；第三方脚本用 `daimon_run_cached_script` / `daimon_exec_cached_script`，缓存到 `/root/linux-daimon/daimon`。
- 第三方脚本内部可能再次访问 GitHub，外层代理不一定生效。例如国内 starship 直接下载 release 包，不走官方脚本。
- 下载或校验失败必须停止当前功能。

## 5. 安装与卸载

- 缺少命令时用 `daimon_require_cmd <命令> [包名]` 安装并复检，rclone 用 `rclone_require`。缺少配置、凭据或运行中的服务时只给提示。
- 安装后检查实际命令、服务或关键配置；失败时不写入初始化配置。
- 卸载用 `remove`：未安装的包跳过，卸载失败返回非零。只有卸载成功后才能删除配置和数据目录。
- apt 操作要避免 needrestart 和配置文件交互阻塞。

## 6. 用户文件

- 写入 `.bashrc` 的配置块必须有起止标记，重复安装先删旧块，卸载删除对应块；不能用 `return` 中断 `.bashrc`，ble.sh 块放在末尾。
- 修改 `.bashrc` 后在最后统一 `exec bash`，中途不反复 `source`。
- 不覆盖、不删除用户自己的文件：同名 Nginx 站点先确认再覆盖；crontab 的“其他脚本”只加定时任务，不改内容。
- 不自动创建持久化备份，只允许用户主动触发的备份和短生命周期的临时文件。
- 修改 crontab 前用 `rsync_cron_read` 读取，读取失败时不写入。

## 7. SSH / 防火墙

- SSH 端口从 `sshd -T` 检测，不写死；UFW 和 fail2ban 跟随实际端口。
- SSH 修改统一走 `ssh_transaction_apply`（等待新连接确认）或 `ssh_transaction_commit`（自动验证后直接生效），失败必须回滚。
- `sshd_config.d` 中靠前的文件会覆盖主配置，判断状态以 `sshd -T` 为准。
- 不保存或恢复整套防火墙规则，只处理带 `daimon` 标记的规则。

## 8. 服务

- Docker：Compose 自动更新按项目去重，cron 时间错开。
- 证书目录为 `/root/domain/<域名首段>`；该目录已被其他域名占用时用完整域名。
- Bitwarden：配置后验证 `[BitwardenBackup]`；备份检查 `upload backup file to storage system`；还原前按时间倒序列出备份。
- crontab 同步脚本放在 `/root/linux-daimon/backup-sh`，日志在 `/var/log/rclone`。

## 9. 文档

- `docx/README.md` 按菜单顺序说明功能，工具表格的编号和名称必须与菜单一致，并维护“第三方脚本引用”表（只列会被执行的外部脚本）。
- `docx/COMMANDS.md` 说明每个选项背后的核心命令。
- 文档只写当前行为，不写修改过程和历史记录。
