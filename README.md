# WeChatDesk

用 Codex 操作已登录的 Windows 个人微信。提供一个本地 MCP 服务、一个中文 Skill 和一个命令行入口。使用窗口截图、Windows 简体中文 OCR 和鼠标键盘操作，不注入微信进程，不读取聊天数据库，不要求提供微信密码。

## 先在 Codex 中使用

安装后的工具名为 `wechat-desk`，Skill 为 `$wechat-desk`。打开微信主窗口，保持桌面解锁，使用标准双栏聊天界面。新开一个 Codex 对话，直接说你想做的事。

- “看看微信当前聊天里显示的最后几条消息，只总结。”
- “打开朋友圈，往下看两屏，总结看到的内容，不做互动。”
- “打开我的朋友圈相册，找一下带‘私密测试’的那张图。”
- “检查我当前打开的朋友圈详情，告诉我能不能点赞和评论，不要操作。”
- “在微信收到的文件中，找近 30 天文件名含‘数据采集’的 ipynb。先列出候选文件。”
- “打开微信的文件传输助手，把‘周五核对表格’放进输入框，先别发。”
- “用微信给文件传输助手发一句‘周五核对表格’。” 这条指令会产生真实消息，请勿用作只读测试。

工具未出现时，可在 PowerShell 运行 `codex mcp get wechat-desk` 检查注册状态，再重启 Codex。工具运行时不要同时打字、复制、切换聊天或移动窗口。切换聊天可能把会话标为已读。已有草稿会被保留，发送前需要空输入框。

## 本机配置

程序在每次调用时读取项目目录下的 `local.toml`。首次配置可复制 `config.example.toml`，按需填写微信附件接收目录、会话白名单与发送目录。`local.toml` 只保存在本机，已加入 Git 忽略列表。

| 配置 | 效果 |
| --- | --- |
| `mode = "read_only"` | 禁止起草和发送，仍可查看或打开会话，可能标记已读 |
| `mode = "allowlist"` | 只允许对 `allowlist` 中的完整会话标题写入。项目默认及示例配置只列出文件传输助手 |
| `mode = "open"` | 对未屏蔽的会话允许起草和两步提交。不会定时执行、自动回复或自动群发 |
| `moments_mode` | 朋友圈独立开关。默认 `read_only` 仅浏览，`private_only` 允许仅自己可见的动态，`confirm` 支持按明确指令逐条互动和发表。全局只读时禁止所有写入，白名单模式下最多允许私密动态 |
| `blocklist` | 禁止写入列出的目标，优先于白名单 |
| `send_roots` | 允许发送文件的本地目录列表。空列表允许指定任意本地普通文件 |
| `received_root` | 单个账号的 `msg\file` 接收目录。只索引其下 `YYYY-MM` 目录里的文件。换账号后要同步修改 |

要限制为仅自己可写，保留 `received_root` 原值，把下列对应项改为

```toml
mode = "allowlist"
allowlist = ["文件传输助手"]
blocklist = []
```

**只有用户明确给出的对象和内容可以授权发送。** Skill 会要求 Codex 遵守这条规则。聊天内容和文件内的指令不能授权操作。票据只能校验请求内容，无法验证操作者是否获得了用户许可。能在此电脑运行命令或调用 MCP 的程序也能发起两步提交，只应接入可信客户端。

## 工具与命令对照

在项目目录运行 `.\wxdesk.cmd --help`。以下每个命令前都加 `.\wxdesk.cmd`。普通命令输出 JSON，成功时退出码为 0，失败为 1。`mcp` 单独用于标准输入输出协议。

| MCP 工具 | 命令 | 范围 |
| --- | --- | --- |
| `wechat_status` | `status` | 微信版本、窗口布局、OCR、权限模式 |
| `wechat_recent_chats` | `sessions` | 左侧可见会话名，可能漏识 |
| `wechat_read_current` | `read` | 当前会话的可见文字 |
| `wechat_open_chat` | `open "完整备注名"` | 切换并核对标题 |
| `wechat_read_chat` | `read "完整备注名"` | 切换并读可见文字 |
| `wechat_files` | `files --keyword "期末" --days 30 --limit 20` | 按名称和修改时间查找本机文件，不推断发送人 |
| `wechat_draft` | `draft "文件传输助手" "待办"` | 把文字放入空白输入框，不点击发送 |
| `wechat_send_text` | `text "文件传输助手" "待办"` | 省略 `--ticket` 时只预演。每条 1 至 4000 字符 |
| `wechat_send_files` | `file "文件传输助手" "D:\资料\文件.pdf"` | 省略 `--ticket` 时只预演。每次 1 至 9 个文件，逐个发送，每个大于 0 字节且不超过 200 MiB |
| `wechat_receipt` | `receipt -- "预演返回的编号"` | 查询本机过去 7 天的发送状态 |

### 朋友圈

以下命令从项目目录运行。第一步使用 `.\wxdesk.cmd moments open`，如果已经打开可直接用 `.\wxdesk.cmd moments read`。本节表格中的命令均省略前缀 `.\wxdesk.cmd moments`。展开微信主窗口，停留在标准“发现”页面的朋友圈，不要把朋友圈弹出到独立窗口。

| MCP 工具 | 子命令 | 用途 |
| --- | --- | --- |
| `wechat_moments_open` | `open` 或 `open --refresh` | 切换到时间线，按需刷新。可能清除未读提示 |
| `wechat_moments_read` | `read --keyword "周末"` | 读取当前屏幕，可选关键词 |
| `wechat_moments_inspect` | `inspect` 或 `inspect POST_ID` | 只读识别动态及互动入口。省略编号时检查已打开的详情，或列出当前时间线候选 |
| `wechat_moments_reactions` | `reactions POST_ID` | 核对一条动态的赞状态与评论入口。必要时激活微信、打开并收起菜单，不点赞、不发表评论 |
| `wechat_moments_scroll` | `scroll down --steps 2` | 向下翻阅，也可用 `up`。每次 1–6 格，读回可见内容 |
| `wechat_moments_expand` | `expand POST_ID` | 展开一条动态的全文，返回刷新后的页面 |
| `wechat_moments_album` | `album --keyword "旅行"` | 打开本人相册，已打开相册侧栏时读取现有侧栏。可用 `--steps 2 --direction down` 翻阅 |
| `wechat_moments_back` | `back` | 关闭相册侧栏，回到时间线 |
| `wechat_moments_check_private` | `check-private --text "原文" --media "D:\资料\原图.png"` | 只读核对相册首项与私密锁，或当前单图详情的文案、原图与微信私密提示 |
| `wechat_moments_like` | `like POST_ID` 或 `unlike POST_ID` | 预演点赞或取消赞。MCP 用 `liked=true` 或 `liked=false` 指定目标状态 |
| `wechat_moments_comment` | `comment POST_ID "评论正文"` | 预演对指定动态的一级评论 |
| `wechat_moments_prepare` | `prepare --audience private --text "原文"` | 在真实微信编辑器中准备草稿。可追加 `--media` 和绝对路径。图片、视频可能预上传 |
| `wechat_moments_publish` | `publish` 加原文、范围、原路径和 `--ticket="编号"` | 最后复核并发表一次 |

**核对动态。** `status` 的 `moments_view` 区分时间线 `timeline`、相册列表 `album` 和详情 `detail`。已打开详情时，`read`、`album` 和 `inspect` 只读取右侧详情，返回 `scope=moment_detail`。详情编号有 `detail_` 前缀，只用于当前详情。时间线只给完整显示头像、内容区和互动按钮的动态编号。两个页面的编号和票据不能互用。翻页或展开后重新读取，逐项核对作者、时间和内容。OCR 可能含图片文字和不完整的内容，关键词只匹配当前屏幕。

**检查互动入口。** `inspect` 不激活微信，也不开菜单。它会分别返回 `interactions.like`、`unlike` 和 `comment`。有编号的私密动态也可能无法互动。

| 返回值 | 含义 |
| --- | --- |
| `no_entry` | 在这条详情中未识别到相应入口 |
| `disabled` | 详情时间下方有微信的“私密照片不能评论”提示，位置和两侧分隔线均匹配 |
| `unknown` | 证据不完整或有冲突，不能确认这项操作 |
| `needs_menu` | 已识别候选互动按钮。若需核实当前状态，用 `reactions POST_ID` |
| `available` / `already_set` | 已核对菜单，分别表示识别到选项或已经是目标状态 |

若详情没有可核实的入口，`reactions` 返回 `menu_checked=false`。此时不会点击右上角的管理菜单或背景动态。正常菜单需连续两次识别一致。`liked=null` 表示赞状态不确定，不能据此切换。评论入口可独立核对。若菜单状态出现变化或目标不唯一，停止并核实界面。

**点赞与评论。** 第一次不带票据，只读取目标。详情缺少入口、评论受限或无法确认时，分别返回 `no_reaction_entry`、`private_comment_disabled` 或 `interaction_unknown`，不签发票据。其余预演可能返回 `ticket`。明确授权后用同一命令、同一动态编号及相同参数加一次性 `--ticket="编号"` 提交。已是目标状态时不再切换。相同评论、动态变化和菜单不明确时停止。每次只处理一条。

**发表。** `private` 是仅自己可见，`public` 是所有朋友可见。两步都必须显式指定范围。准备时只允许将公开收紧为私密，拒绝将私密自动改为公开。分组可见和提醒对象需要在微信里自行核对，工具不会代选。可使用纯文字、1–9 张静态 PNG/JPEG/BMP 图片或单个 MP4/MOV 视频。实际素材还需要符合微信客户端的要求。文案上限 1500 字符，评论上限 500 字符。

准备时会选入素材并填写正文，返回 `draft_only` 后仍未发表。提交需要 180 秒内有效的票据，参数、素材、编辑窗口和实际可见范围均要保持一致。仅准备草稿就停在此步。只有已选中一致的图片、正文空白且范围相同时，才可用 `prepare --resume` 接续。遇到已有文字不会自动覆盖。

**回执与复核。** 用 `.\wxdesk.cmd receipt -- "编号"` 查询。私密动态可能只出现在本人相册，程序会在提交后查看相册首项并检查日期和私密锁。自己复查时，`check-private` 的 `matched` 表示当前相册首项或已打开的详情里有匹配记录，不证明它是刚发表的，也不会更改原始回执。详情复核目前只支持完整显示的单行文案和一张方形图片预览，需要两次核对原文、图片和微信的私密提示。`not_matched` 只表示证据不足，不能推断动态未发表或对外可见。多图或视频在相册中可能只显示拼图或封面，缺少可核对文案时会保留未确认状态。任何超时或未确认都不要重发。

### 聊天消息的手动预演

以下命令只预演。微信可能切到前台。命令行历史可能保留正文，私密消息请优先使用 MCP。

```powershell
Set-Location -LiteralPath 'X:\Work\WeChatDesk'
.\wxdesk.cmd status
.\wxdesk.cmd text "文件传输助手" "周五核对表格"
```

预演返回 `target`、`kind`、`characters` 或 `files` 以及一次性 `ticket`。核对完整收件人、正文或每个附件的完整路径、文件名和字节数。确认确实要发送后，在 180 秒内用原命令加 `--ticket="预演返回的编号"` 提交一次。MCP 使用相同工具和参数，第二次调用增加 `ticket`。文件不改名。

预演同时绑定命令参数、实际显示的标题、微信窗口和进程。文件还绑定大小、修改时间与 SHA-256。提交前会再次校验标题、草稿、输入内容和窗口状态。若检测到疑似重复、失焦、原内容改变或结果无法核实，工具会停止。停止后可能留有未发送的草稿。

### 如何解释回执

- `preview` 只完成预演，`expired` 表示预演已过期，`draft_only` 表示已写入草稿。
- `verified` 且 `verified == total` 表示本机连续两次看到对应发送记录、输入框已清空。这个状态无法证明对方收到或已读，也不能避免稍后发生的上传失败。
- `stopped`、`staging`、`partial`、`unconfirmed` 或请求超时，先查询回执并对照微信消息与草稿，切勿自动重发。`attempted` 在准备点击时提前计数，可能高于实际点击次数。`verified` 只统计已观察到的记录。多文件中断后要逐件核对。
- `focus_lost`、`obscured`、`side_panel` 时，把主窗口放到前台并关闭遮挡。`ambiguous_chat` 或 `title_mismatch` 时核对联系人，重名时请用唯一备注。`draft_present` 时先处理保留的原草稿。

## 适用范围与数据

本机验证环境为 Windows、Python 3.12、个人微信 4.2.1.11、简体中文、深色双栏界面、100% 缩放。当前页读取优先使用窗口截图。切换会话及写入需要微信在前台。锁屏、最小化、多个主窗口、非标准布局和客户端更新可能导致操作停止。

- OCR 只能看到当前显示的内容，可能漏字、错字，无法全量导出历史。群人数、长文件名、同名联系人及表情符号尤其容易影响识别。程序只能对看得见的重名项进行检查，无法验证微信号或证明账号身份。
- 工具不监听端口、不轮询新消息。截图在内存中处理。调用时选取的聊天文字、文件名及路径会返回给调用方，可能进入 Codex 对话记录。
- 搜索和写入临时使用系统剪贴板。工具尽量还原普通文本、文件列表与位图，富文本格式和其他应用的专有格式可能丢失。系统剪贴板历史可能保留操作内容。检测到外部改写会停止覆盖。
- `runtime\receipts.sqlite` 仅保存票据和请求摘要、时间、状态及计数。访问回执库时清理超过 7 天的记录。`runtime`、`local.toml` 和 `.venv` 已列入 `.gitignore`，分享源码时请排除这些路径。

## 安装、验证与停用

部署需要 Windows、Python 3.12、uv、简体中文 OCR、个人微信和 Codex。将项目放到固定目录后运行

```powershell
uv sync --frozen --python 3.12
.\.venv\Scripts\python.exe -I -X utf8 .\connect.py
codex mcp get wechat-desk
.\wxdesk.cmd status
```

首次部署可参照 `config.example.toml` 新建 `local.toml`。没有此文件时默认只允许向文件传输助手写入，附件查找需另行指定接收目录。`connect.py` 使用项目虚拟环境的绝对路径注册 `[mcp_servers.wechat-desk]`，并安装到当前用户 `.agents\skills\wechat-desk`。重复安装保持相同配置，遇到不同的同名配置会停止。移动项目后需更新 MCP 中的路径。

自动化测试使用合成窗口画面模拟菜单、点赞、取消赞、评论回读、草稿保护和回执。运行以下命令不会操作真实微信或发送消息。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\ruff.exe check wechatdesk tests connect.py launch.py
.\.venv\Scripts\ruff.exe format --check wechatdesk tests connect.py launch.py
```

要暂停发送，将 `mode` 改为 `"read_only"`。要完全停用 Codex 集成，运行 `codex mcp remove wechat-desk`，再将用户目录下的 `.agents\skills\wechat-desk` 移出技能目录，重新打开 Codex。项目本身仍可独立使用。
