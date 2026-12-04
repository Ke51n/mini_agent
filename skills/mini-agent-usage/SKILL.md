---
name: mini-agent-usage
description: mini_agent 的跑法：单轮、交互、续聊、状态文件在哪。
---

# mini-agent Skill

mini_agent 自己怎么跑、状态落在哪。改代码的约定看 `conf/AGENTS.md`，这里只管命令行和文件位置。

## How to Run

    python mini_agent/main.py "只回答两个字：ok"     单轮，答完退出
    python mini_agent/main.py --chat                交互，Ctrl+C 只断当前轮，/exit 退出
    python mini_agent/main.py --resume 20261127_113147_20916
    python mini_agent/main.py --sessions            列出历史会话 id
    python mini_agent/main.py --cron                jobs.json 到期就跑
    python mini_agent/main.py --weixin              个人微信 bot（只收文字）
    python mini_agent/main.py --ping / --tools      接口自检 / 看全部工具与参数

`--resume` 只收完整会话 ID（`YYYYMMDD_HHMMSS_<pid>`，同一秒开多个再带 `_序号`）；写错直接报错退出。

## 状态文件

    sessions/<id>.jsonl      一会话一文件：system 原文、每步工具结果与 usage；步数用完那句收尾指令也在里面，续聊看得见
    conf/config.yaml         全部参数（5 段 32 项），含密钥不外传
    conf/SOUL.md  RULES.md  AGENTS.md      身份 / 规则（工具约定 + 纪律） / 工程约定
    conf/COMPACT.md          压缩摘要模板，{target} 是 token 预算
    conf/jobs.json  mcp.json               定时任务 / 外部工具服务器
    conf/MEMORY.md  USER.md                笔记 / 画像：第一次 persona 写才生成
    conf/TODO.json                         待办：第一次 todo 写才生成
    conf/weixin_auth.json                  微信登录态：扫码成功才生成，删了下次重扫，别外贴
    conf/weixin_chats.json                 谁对应哪份会话：那个号的第一条消息才生成
    test/                    十二个测试探针（本地，不进版本库），python test/_all.py，退出码 0 = 全过
    out/                     cron 日志、proc 日志、超长工具结果全文（入口启动时建目录，整个目录不进版本库）

代码、`conf/` 的 md/yaml/json、`skills/` 全进版本库；被挡的是运行时状态——`conf/MEMORY.md`、`conf/USER.md`、`conf/TODO.json`、`conf/weixin_auth.json`、`conf/weixin_chats.json`、`conf/.state.lock`、`conf/.*.tmp`、`sessions/`、整个 `out/` 和 `test/`。前五样出厂都没有（读时当空库 / 空清单，第一次写才生成，写的时候自己建父目录），`out/`、`sessions/` 由 `config.ensure_dirs()` 在某入口真跑时建。`config.yaml` 随仓库带着（含 api_key，别外传），登录态删了重新扫码。

## Pitfalls

- 工具返回超长别自己截断，交给 `ui.clip()` 落盘。
- 记忆不去重不截断；同一件事先 `persona action=list` 看原文再 replace。
- `MEMORY.md` / `USER.md` 走 `persona`（target=memory/user）；`write_file` / `patch` 也能改，但没校验。两份第一次写才生成，读的时候当空库。角色设定在 `conf/SOUL.md`，出厂带一份默认人设，直接改文件。
- 改 `conf/*.md` 下一轮就生效（system prompt 每轮重拼）；写记忆落盘后下一轮就进 system。
