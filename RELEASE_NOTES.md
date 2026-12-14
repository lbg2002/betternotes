## PinPlan Notes · 轻笺 v0.7.2

- 修复收起到灵动岛后点击「展开」可能先弹出 GNOME 窗口就绪通知的问题。与 Liquid Glass Studio 3.1.1 联动，通过专用事件显示原窗口，由 Shell 使用实际点击时间精准激活，不重复请求 GTK 焦点。
- 保留原有便签 UUID、编辑内容、置顶与多屏位置记忆，不启动新应用或新便签。旧版灵动岛仍兼容普通展开请求。
- 推荐同时升级灵动岛 3.1.1；新版本包含从胶囊位置播放的轻量窗口克隆过渡。GNOME 50 实机焦点及合成动画仍需验证。

## PinPlan Notes · 轻笺 v0.7.1 — GNOME 50 原生 Wayland 候选版

- 进一步完善显示器身份获取与窗口恢复的时序，首次收起继承编辑窗口所在显示器及相对位置，随后独立记忆。
- 修正应用退出时的 D-Bus 监听清理和 GTK 窗口动作组；新增实际 D-Bus 动作读取、变化和拒绝外部修改测试。
- 扩展兼容声明暂仅 GNOME 50。没有 GNOME 50 真机验收，仍为预发布，不推送至应用内稳定更新。

## PinPlan Notes · 轻笺 v0.7.0 — Wayland 原生候选版

- 不再强制 XWayland，也不再使用 X11 置顶脚本。独立 GNOME Shell 扩展通过 Mutter 管理轻笺窗口。
- 普通便签和计划默认置顶，列表图钉独立；每张便签可设置窗口置顶与跨工作区显示，选择持久保存。
- 小球和长条默认置顶，展开、球、长条分别记录显示器与相对位置，缺失显示器回退到主屏可用区域。
- 事件驱动，无独立后台服务；位置写入合并，扩展只识别本应用进程及 GTK 窗口只读动作。
- 扩展未启用时正常编辑、保存与折叠；不改便签数据库结构。
- 安装 DEB 后如未发现扩展，请注销重新登录，再运行 `gnome-extensions enable pinplan-desktop@lbg2002.github.io`，重新打开轻笺。
- 这是候选版：CI 检查 GTK 动作、几何算法和 DEB；GNOME 50 真机窗口层级、多屏恢复、扩展重载仍需验证，不能将 CI 当作真机验收。

## PinPlan Notes · 轻笺 v0.6.1

- 修复 GNOME Wayland 会话下普通便签、计划窗口和折叠小球/长条无法自动置顶的问题：检测到 XWayland 时优先使用 X11，并保留 Wayland 回退和显式 GDK_BACKEND 覆盖。
- 保留打开便签自动置顶；右上角更多操作新增独立的「窗口始终置顶」开关（当前打开窗口有效），与主界面列表图钉互不影响。
- 折叠浮窗保持置顶；展开时恢复窗口的置顶选择。快速切换时合并并串行发送窗口管理器请求。
- 增加后端选择和 X11 窗口层级回归测试。原生 Wayland 无法由客户端主动置顶；GNOME 50 真机表现仍需验证。
- 不修改便签数据库结构。

可在「首选项 → 关于 → 检查更新」升级，或下载 `pinplan-notes_0.6.1_all.deb`。

## PinPlan Notes · 轻笺 v0.6.0

- **便签局部文字编辑全面升级：**
  - **选中即弹悬浮格式条：** 划选任意局部文字即可在上方原地弹出迷你格式条（加粗、斜体、删除线、行内代码、暖黄/青绿荧光笔高亮、重点红字、清除格式），无需打开顶部栏也能一秒排版。
  - **输入态样式与不抢焦点工具栏：** 未选中文字时先按 `Ctrl+B` 或点击工具栏按钮即可直接以加粗/高亮/配色继续打字；支持暖黄/青绿/樱粉/晴蓝荧光笔、4 种重点文字色、`H1/H2` 标题、引用块、编号列表与 `Ctrl+\` 清除格式；所有格式操作纳入 `Ctrl+Z` 单步撤销栈。
  - **行首 Markdown 快捷触发 + 便签内查找：** 行首输入 `- ` / `1. ` / `> ` / `# ` / `## ` 自动转换列表、引用或标题；新增 `Ctrl+F` 便签内高亮查找与底部实时字数/行数统计。
  - **交互式深色适配 Markdown 预览：** 修复深色模式代码块对比度，预览视图支持直接点击链接打开浏览器，以及直接勾选 `[ ]` 待办框同步回源码。
- **计划清单优先级与灵动岛番茄专注：**
  - 单条任务支持「普通 / 中 / 高」三档优先级色标、底部智能排序、`↑/↓` 切换条目与 `Alt+↑/↓` 键盘调序。
  - 新增单条任务**番茄专注倒计时**（15/25/45 分钟），自动推送 `timer` 实时倒计时到 Liquid Shell 灵动岛，并支持在灵动岛上直接点击「完成 / 展开 / 停止」；任务到期同步推送灵动岛提醒。
  - 便签与计划右上角「更多操作」支持**窗口透明度调节（60%-100%）**、**便签 ↔ 计划一键互转**、**复制/导出为 Markdown**。
- **桌面工作流完善：** 启动时自动恢复上次退出前打开或收起（小圆球 / 圆角长条 / 灵动岛）的桌面便签状态；补全快捷键说明与工具栏全中文汉化。

Ubuntu / Debian 用户可在应用内「首选项 → 关于 → 检查更新」一键升级，或下载 `pinplan-notes_0.6.0_all.deb` 覆盖安装。

## PinPlan Notes · 轻笺 v0.5.0

- **灵动岛折叠联动（Dynamic Island）：** 新增「收到灵动岛」收起方式（可在首选项设置默认样式，或在便签/计划收起按钮右键直接选择「小圆球 / 圆角长条 / 收到灵动岛」）。支持在 Liquid Shell 灵动岛中展示实时计划进度条、待办预览、快捷操作（展开、完成下一项、打开主界面）与快速回复追加任务/文本；若未检测到灵动岛扩展，将自动平滑回退为圆角长条。
- **便签与计划卡片美化：** 全新卡片视觉层级与顶部色条、类型角标（便签/计划）、更新时间与置顶徽章；计划卡片直接预览任务勾选列表、逾期/今日到期状态点与紧凑完成度进度条。
- **计划编辑体验优化：** 计划条目卡片化排版、新增一键设置截止日期按钮与语义化到期标签（逾期/今天/明天）、底部百分比与全部完成徽章，修复截止日期换行转义显示问题。
- **便签置顶与分类筛选：** 支持数据库持久化置顶（自动排在最前）、主界面「全部 / 便签 / 计划」快捷筛选栏、中英文混合子串与标签搜索增强、修复回收站笔记影响标签计数的问题。

Ubuntu / Debian 用户可在应用内「首选项 → 关于 → 检查更新」一键升级，或下载 `pinplan-notes_0.5.0_all.deb` 覆盖安装。

## PinPlan Notes v0.4.8

- 改用桌面默认显示后端，减少经 XWayland 的输入链路。Wayland 下由桌面管理窗口置顶。
- 中文组词期间暂停自动保存。编辑内容后合并便签列表刷新，避免重建标签和回收站。
- 「首选项 → 关于」新增版本显示、GitHub 稳定版检查及 DEB 应用内更新。安装前校验 SHA-256，成功后重新打开应用。
- 包含 v0.4.7 候选版的 Markdown 预览和返回主界面按钮。

Ubuntu / Debian 用户可下载 `pinplan-notes_0.4.8_all.deb` 安装或覆盖升级。
# PinPlan Notes · 轻笺 v0.4.6

**正式稳定版 / Stable release**

轻量、离线、支持简体中文与英语的 Linux 桌面便签和任务清单工具。本版本已经根据 Ubuntu 26.04 GNOME 环境的实际使用反馈调整折叠交互。

## 本版重点 / Highlights

- **即时折叠与展开：** 便签和计划可以收起为可拖动的小圆球或圆角长条，点击立即还原。
- **更稳定的窗口行为：** 移除透明等待、重复坐标修正和延迟展开；窗口位置由 GNOME / 窗口管理器决定。
- **计划清单：** 勾选完成、灰色完成态、拖拽排序、Enter 连续创建、进度条、收起完成项、删除撤销。
- **常用功能：** 富文本便签、8 种颜色、标签、搜索、字体与字号、中文设置、计划模板、截止日期提醒、JSON 备份导入导出。
- **轻量 DEB：** 使用发行版提供的 Python/GTK4/Libadwaita 共享依赖，不捆绑大型运行时。
- **兼容已有数据：** 保留内部应用 ID 和原有 SQLite 数据路径。

## 界面预览 / Screenshots

| 主界面 | 计划清单 |
|:--:|:--:|
| ![Main window](https://raw.githubusercontent.com/lbg2002/betternotes/v0.4.6/assets/screenshots/home.webp) | ![Checklist window](https://raw.githubusercontent.com/lbg2002/betternotes/v0.4.6/assets/screenshots/plan.webp) |

| 普通便签 | 首选项 |
|:--:|:--:|
| ![Sticky note](https://raw.githubusercontent.com/lbg2002/betternotes/v0.4.6/assets/screenshots/note.webp) | ![Preferences](https://raw.githubusercontent.com/lbg2002/betternotes/v0.4.6/assets/screenshots/preferences.webp) |

## 下载和安装 / Installation

下载下面的 **`pinplan-notes_0.4.6_all.deb`** 附件，在下载目录执行：

```bash
sudo apt install ./pinplan-notes_0.4.6_all.deb
```

适用于兼容依赖的 Ubuntu / Debian 桌面；主要针对 Ubuntu 26.04 GNOME 的实际反馈优化。升级前建议先在软件中**导出 JSON 备份**。原 `betternotes-lite` DEB 可以通过 apt 替换，Snap 版可能使用独立数据目录，**不会自动迁移**。

**注意：** DEB 文件体积不包含 apt 安装的系统 GTK/Python 依赖。置顶依赖 XWayland/X11 机制；不同窗口管理器的定位行为可能不同。

## 致谢 / Acknowledgements

PinPlan Notes 是从 [0xpaperhead/BetterNotes](https://github.com/0xpaperhead/betternotes) 派生的非官方社区项目，继续遵循 **GPL-3.0-or-later** 许可并保留上游贡献者署名。感谢用户提供测试与交互反馈。本项目的功能规划、代码修改、问题分析、测试设计和说明文档得到 **OpenAI GPT-6** 辅助。

*GPT-6 assisted feature planning, code refinement, test development and documentation. Credit to the original BetterNotes contributors and the community maintainer.*

更多说明：[README](https://github.com/lbg2002/betternotes#readme) · [Issues](https://github.com/lbg2002/betternotes/issues)
