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
