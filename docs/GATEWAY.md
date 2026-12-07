# 邮件网关实现说明

邮件网关把老板邮箱变成公司的唯一指令入口。它只接受
`owner_email` 发出的、主题符合协议的未读邮件；市场部报告和研发部报告均通过
SMTP 发回同一地址。

## 组件

- `company.py` / `python -m spirit_company`：命令行入口。
- `spirit_company/mail.py`：QQ IMAP SSL 收件和 SMTP SSL 发件。
- `spirit_company/commands.py`：严格解析老板指令主题。
- `spirit_company/state.py`：SQLite 任务状态机、邮件幂等和待发邮件队列。
- `spirit_company/codex_runner.py`：以部门 Agent 提示词调用本机 `codex exec`。
- `spirit_company/secrets.py`：用当前 Windows 用户的 DPAPI 加密 QQ 授权码。

项目只使用 Python 标准库，不把邮箱授权码、Cookie 或 Codex 登录信息写入配置。

## 指令协议

老板发送以下主题之一：

```text
【公司指令】【市场调研】调研内容
【公司指令】【批准研发】MR-XXXXXXXXXX 可选的补充要求
```

为了兼容部分邮件客户端，也接受半角方括号。其他主题不会被执行，也不会被网关
标记为已读。非 `owner_email` 发件人的公司指令会被拒绝并记录。

市场调研邮件生成稳定的 `MR-` 报告编号。研发批准只有在对应任务处于
`waiting_approval` 状态时才有效；提前批准、未知编号和重复邮件都不会启动研发。

## Codex 安全边界

市场部命令固定包含：

```text
codex exec --search --sandbox read-only ...
```

研发部命令固定包含：

```text
codex exec --approve-for-me --sandbox workspace-write ...
```

两者都使用临时最终输出文件读取报告。任何命令都不使用
`--dangerously-bypass-approvals-and-sandbox`。每个研发任务只能写
`paths.workspace/MR-任务编号` 独立目录，角色提示词还会
禁止发布上线、消费和联系外部人员。

## 本地初始化

1. 将 `config/company.example.json` 复制为 `config/company.json` 并确认邮箱和路径。
2. 在 QQ 邮箱设置中开启 IMAP/SMTP 服务并生成授权码。授权码不是 QQ 密码。
3. 运行 `python company.py setup-secret`，在隐藏输入框中粘贴授权码。
4. 运行 `python company.py doctor`。该命令只检查本地文件、Codex 和加密授权码，
   不连接邮箱。
5. 先运行 `python company.py once` 做一次收件测试，再运行 `python company.py run`。

后台循环应保持单实例运行。任务进程被中断后，下次启动会把 `running` 状态恢复为
`pending`；因此 Agent 可能重新执行，但相同指令邮件不会创建第二个任务。

## 可靠性语义

- 收件：以 `Message-ID`（缺失时使用 IMAP UID）去重。
- 状态：SQLite 事务保证市场报告必须先完成，老板才能批准研发。
- 发件：使用持久化 outbox 重试。SMTP 成功后、数据库记账前若机器掉电，极端情况下
  可能收到一封重复报告；邮件使用确定性的 `Message-ID` 便于客户端去重。
- 失败：Agent 失败会进入 `market_failed` 或 `rd_failed`，并向老板发送失败摘要，绝不
  自动越过审批阶段。

## 测试

```text
python -m unittest discover -s tests -v
```

测试不访问网络，覆盖指令解析、稳定任务编号、重复邮件、研发审批状态机和 Codex
命令安全参数。

