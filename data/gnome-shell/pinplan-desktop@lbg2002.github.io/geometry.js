// SPDX-License-Identifier: GPL-3.0-or-later
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
export function capture(rect, area, monitor) {
    return {monitor, x: clamp((rect.x-area.x)/Math.max(1,area.width-rect.width),0,1),
        y: clamp((rect.y-area.y)/Math.max(1,area.height-rect.height),0,1)};
}
export function valid(saved) {
    return saved && typeof saved.monitor === 'string' &&
        Number.isFinite(saved.x) && Number.isFinite(saved.y) &&
        saved.x >= 0 && saved.x <= 1 && saved.y >= 0 && saved.y <= 1;
}
export function restore(saved, area, rect) {
    return {x: Math.round(area.x + clamp(saved.x,0,1)*Math.max(0,area.width-rect.width)),
        y: Math.round(area.y + clamp(saved.y,0,1)*Math.max(0,area.height-rect.height))};
}
export function chooseMonitor(saved, monitors, primary) {
    return monitors.find(m => m.key === saved.monitor)?.index ??
        monitors.find(m => m.index === primary)?.index ?? monitors[0]?.index ?? -1;
}
