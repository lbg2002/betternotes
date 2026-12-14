## PinPlan Notes · 轻笺 v0.7.1 — GNOME 50 原生 Wayland 正式版

- 原生 Wayland：移除 X11 置顶脚本及强制 XWayland，独立 PinPlan Desktop 扩展实现便签和计划的自动置顶、独立置顶与跨工作区开关。
- 多屏位置记忆：展开窗口、悬浮球、长条分别记忆显示器与相对坐标，首次收起继承编辑窗口位置，缺失显示器回退至主屏。
- 事件驱动，无独立后台进程或持续窗口轮询；合并位置写入，限定管理本应用窗口。
- 灵动岛保持可选联动，扩展关闭后仍可编辑与保存，便签数据库结构不变。

### 安装

下载 `pinplan-notes_0.7.1_all.deb`，使用 apt 覆盖安装。安装后若扩展未被识别，注销重新登录，再执行：

```bash
gnome-extensions enable pinplan-desktop@lbg2002.github.io
```

重启轻笺。可通过「首选项 → 关于 → 检查更新」获取正式版。

### 验证与已知限制

保留已通过 [CI #49236411083](https://github.com/lbg2002/betternotes/actions/runs/49236411083) 的原始安装包与标签，不重新编译。Python、schema、GNOME 扩展语法、几何逻辑、GTK/D-Bus 动作及 DEB 构建通过。GNOME Shell 50 真机置顶、双屏恢复、扩展重载及实际功耗尚未验收。本次根据维护者要求转为正式 Release；不将 CI 成功等同于真实 Wayland 桌面验收。扩展仅声明支持 GNOME 50。

如桌面异常，可执行 `gnome-extensions disable pinplan-desktop@lbg2002.github.io` 并重新打开轻笺。
